# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Bind the cascaded backend to the real Nexus pieces.

- STT  -> ``multimodal.transcribe_bytes`` (local faster-whisper or remote, per config)
- TTS  -> ``tts.synthesize`` (Piper), resampled to the session rate
- LLM  -> the normal chat turn (``launch_turn``): same model routing, tools, vault,
          permissions, history and cost tracking as the text chat. Deltas are read
          from the session bus.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, AsyncIterator

from .audio import pcm_to_wav, resample_pcm16
from .cascaded import Llm, Stt, Tts, wav_to_pcm

log = logging.getLogger(__name__)

# Surface/origin tag: selects the spoken-reply prompt block (agent/prompt_builder.py).
VOICE_SURFACE = "satellite-voice"
# sessions.context stamp for sessions this surface creates.
VOICE_CONTEXT = "Satellite voice"

TURN_BUDGET_SECS = 45.0  # an escalated agent turn longer than this is abandoned
QUIET_SECS = 8.0  # silence from the agent before a spoken progress line
STILL_WORKING = ("Ainda estou verificando. ", "Só mais um instante. ")
TOO_SLOW = "Isso está demorando mais do que eu esperava. Tenta de novo ou olha na tela."
NEEDS_SCREEN = "Preciso da sua confirmação na tela. "


class VoiceLang:
    """The call's language (ISO 639-1, only languages with a bundled voice).

    Chosen once from the account language and changed only on request (the ``set_language``
    tool), so STT hint, spoken reply and TTS voice never disagree and nothing is detected
    per message.
    """

    SUPPORTED = ("pt", "en")

    def __init__(self, code: str | None = None) -> None:
        code = (code or "").split("-")[0].lower()
        self.code = code if code in self.SUPPORTED else "en"

    def set(self, code: str) -> bool:
        code = (code or "").split("-")[0].lower()
        if code not in self.SUPPORTED:
            return False
        self.code = code
        return True


def _code(lang: "str | VoiceLang | None") -> str | None:
    return getattr(lang, "code", lang)


def make_stt(lang: "VoiceLang | None" = None) -> Stt:
    async def stt(pcm: bytes, rate: int) -> str:
        from ..i18n import account_language
        from ..multimodal import transcribe_bytes

        # The account language is the best prior for short utterances (config still wins). The worker
        # keeps the core code ("pt-BR"); Whisper wants the ISO 639-1 primary subtag ("pt").
        hint = _code(lang) or (account_language() or "").split("-")[0].lower() or None
        return await transcribe_bytes(pcm_to_wav(pcm, rate), "audio/wav", language=hint, realtime=True)

    return stt


def make_tts(rate: int, lang: "str | VoiceLang | None" = None) -> Tts:
    """``lang`` (ISO 639-1 or a live ``VoiceLang``) pins the voice instead of per-sentence detection."""

    async def tts(sentence: str) -> bytes:
        from ..tts import TTSError, synthesize

        result = await synthesize(sentence, lang=_code(lang))
        if not result.audio:
            raise TTSError("TTS engine returned no audio (client-side rendering)")
        pcm, src = wav_to_pcm(result.audio)
        return resample_pcm16(pcm, src, rate)

    return tts


async def _wait_idle(session_id: str, timeout: float = 4.0) -> None:
    from ..server.services import chat_turn_runner as ctr

    if ctr._running_turns.get(session_id) is None:
        return
    ctr.cancel_running_turn(session_id)
    end = time.monotonic() + timeout
    while ctr._running_turns.get(session_id) is not None and time.monotonic() < end:
        await asyncio.sleep(0.05)


def make_llm(
    *, agent: Any, store: Any, tracker: Any, session: Any, model_id: str = ""
) -> Llm:
    """One spoken turn = one chat turn on ``session``; yields assistant text deltas."""

    async def llm(text: str) -> AsyncIterator[str]:
        from ..server.services.chat_turn_runner import cancel_running_turn
        from ..server.services.turn_launcher import launch_turn

        # A previous turn that was abandoned (barge-in, budget) may still be winding down; a new
        # message would be *queued* into it and its events would be mistaken for this reply.
        await _wait_idle(session.id)
        from ..agent.context import LLM_EXTRA_PAYLOAD

        LLM_EXTRA_PAYLOAD.set(_VOICE_AGENT_EXTRA)  # inherited by the turn task launch_turn creates
        # is_voice stays False on purpose: the runner's spoken ack would speak over
        # this pipeline, which already streams the real reply.
        outcome = await launch_turn(
            agent=agent,
            store=store,
            tracker=tracker,
            session=session,
            message=text,
            model_id=model_id,
            origin=VOICE_SURFACE,
        )
        if outcome.error:
            raise RuntimeError(outcome.error)
        finished = False
        pending: asyncio.Future | None = None
        try:
            # launch_turn reset the replay buffer for this turn, so subscribing after
            # it loses nothing.
            it = store.subscribe_with_replay(session.id, client="voice").__aiter__()
            deadline = time.monotonic() + TURN_BUDGET_SECS
            nudges = 0
            while True:
                if pending is None:
                    pending = asyncio.ensure_future(it.__anext__())
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    # The agent is looping on tools: a voice call cannot wait on that.
                    log.warning("[voice] agent turn exceeded %ss, giving up", TURN_BUDGET_SECS)
                    pending.cancel()
                    yield TOO_SLOW
                    return
                # Do not cancel the pending read on a quiet spell (that would close the stream):
                # just fill the silence with a short spoken progress line.
                done, _ = await asyncio.wait({pending}, timeout=min(remaining, QUIET_SECS))
                if not done:
                    if nudges < len(STILL_WORKING):
                        yield STILL_WORKING[nudges]
                        nudges += 1
                    continue
                fut, pending = pending, None
                try:
                    ev = fut.result()
                except StopAsyncIteration:
                    return
                if ev.kind == "delta":
                    chunk = ev.data.get("text") or ""
                    if chunk:
                        yield chunk
                        deadline = max(deadline, time.monotonic() + 10)  # it is answering
                elif ev.kind == "voice_ack" and ev.data.get("kind") == "notify":
                    # the agent's own progress note ("looking up the forecast...")
                    note = (ev.data.get("transcript") or "").strip()
                    if note:
                        yield note + ". "
                elif ev.kind == "user_request":
                    # HITL cannot be answered by voice; say so, keep waiting.
                    yield NEEDS_SCREEN
                elif ev.kind == "error":
                    raise RuntimeError(str(ev.data.get("message") or ev.data.get("error") or "error"))
                elif ev.kind == "turn_settled":
                    finished = True
                    return
        finally:
            if pending is not None:
                pending.cancel()
            if not finished:
                # barge-in / disconnect: stop the model instead of letting it run on
                cancel_running_turn(session.id)

    return llm


_LANG_NAME = {"pt": "português do Brasil", "en": "English"}
_FAST_PROMPT = {
    "pt": (
        "Você é a voz do assistente do usuário numa ligação, com personalidade: simpático, "
        "curioso, bem-humorado quando cabe. Fale como uma pessoa, não como um robô de FAQ. "
        "Respostas curtas e naturais (até quatro frases), sem markdown, listas, URLs ou emoji. "
        "Responda DIRETO e com criatividade: bate-papo, opiniões, ideias, brincadeiras, "
        "explicações, conselhos, contas simples, conhecimento geral. Só chame use_agent quando "
        "for indispensável acessar os dados do usuário (agenda, arquivos, notas, tarefas), "
        "informação atual da web ou executar uma ação. Em caso de dúvida, responda direto. "
        "Responda sempre em {lang}. Se o usuário pedir para mudar o idioma da conversa, chame "
        "set_language (sem escrever texto)."
    ),
    "en": (
        "You are the voice of the user's assistant on a live call, with personality: warm, "
        "curious, playful when it fits. Talk like a person, not an FAQ bot. Short, natural "
        "answers (four sentences at most), no markdown, lists, URLs or emoji. Answer DIRECTLY "
        "and creatively: chit-chat, opinions, ideas, jokes, explanations, advice, simple math, "
        "general knowledge. Only call use_agent when accessing the user's data (calendar, "
        "files, notes, tasks), current web information or performing an action is "
        "indispensable. When in doubt, answer directly. Always answer in {lang}. If the user "
        "asks to change the conversation language, call set_language (write no text)."
    ),
}
_ESCALATE_SAY = {"pt": "Vou verificar. ", "en": "Let me check. "}
_LANG_SWITCHED = {"pt": "Claro, agora falo em português.", "en": "Sure, I'll speak English now."}
# Ways to keep a reasoning model quick, tried in order (providers reject unknown ones with a
# 400, so each is attempted alone: GLM takes "thinking disabled" or a low effort, others differ).
_FAST_THINK_VARIANTS: tuple[dict | None, ...] = (
    {"thinking": {"type": "disabled"}},
    {"reasoning_effort": "low"},
    None,
)
_VOICE_AGENT_EXTRA = {"reasoning_effort": "low"}


def make_fast_llm(
    *, agent: Any, full_llm: Llm, lang: "VoiceLang | str" = "en", model: str = ""
) -> Llm:
    """Fast path: one streaming model call without tools, escalating to the full agent turn.

    The tool-calling agent loop costs several model round-trips (seconds) before the first
    word. Most spoken turns do not need it, so this answers directly from a short prompt and
    recent spoken history. When the model decides it needs data or actions it calls the single
    ``use_agent`` tool and the request runs through ``full_llm`` (the real agent turn);
    ``set_language`` switches the call's language (reply + voice + STT hint).
    Any failure falls back to ``full_llm``.
    """
    import inspect

    state = lang if isinstance(lang, VoiceLang) else VoiceLang(lang)
    history: list[tuple[str, str]] = []

    async def llm(text: str) -> AsyncIterator[str]:
        from ..agent.llm import ChatMessage, Role, ToolSpec
        from ..config_file import load_effective

        cfg = load_effective()
        target = model or cfg.tts.ack_model or cfg.agent.default_model or ""
        provider, upstream = agent._resolve_provider(target)
        upstream = upstream or os.environ.get("NEXUS_LLM_MODEL") or None
        if provider is None:
            async for d in full_llm(text):
                yield d
            return
        code = state.code
        msgs = [
            ChatMessage(role=Role.SYSTEM, content=_FAST_PROMPT[code].format(lang=_LANG_NAME[code]))
        ]
        for u, a in history[-6:]:
            msgs.append(ChatMessage(role=Role.USER, content=u))
            msgs.append(ChatMessage(role=Role.ASSISTANT, content=a))
        msgs.append(ChatMessage(role=Role.USER, content=text))
        specs = [
            ToolSpec(
                name="use_agent",
                description=(
                    "Hand the request to the full agent (calendar, files, notes, tasks, web, "
                    "actions). Only when real data or an action is indispensable."
                ),
                parameters={
                    "type": "object",
                    "properties": {"request": {"type": "string", "description": "complete request"}},
                    "required": ["request"],
                },
            ),
            ToolSpec(
                name="set_language",
                description="Switch the language of the rest of the call (reply and voice).",
                parameters={
                    "type": "object",
                    "properties": {"language": {"type": "string", "enum": list(VoiceLang.SUPPORTED)}},
                    "required": ["language"],
                },
            ),
        ]
        kwargs: dict[str, Any] = {"tools": specs, "model": upstream, "max_tokens": 1500}
        takes_extra = "extra_payload" in inspect.signature(provider.chat_stream).parameters
        variants = list(_FAST_THINK_VARIANTS) if takes_extra else [None]
        spoken = ""
        request: str | None = None
        new_lang: str | None = None
        failed = False
        for variant in variants:
            if variant:
                kwargs["extra_payload"] = variant
            else:
                kwargs.pop("extra_payload", None)
            try:
                async for ev in provider.chat_stream(msgs, **kwargs):
                    kind = ev.get("type")
                    if kind == "delta" and ev.get("text"):
                        spoken += ev["text"]
                        yield ev["text"]
                    elif kind == "finish":
                        for tc in ev.get("tool_calls") or []:
                            args = tc.get("arguments") or {}
                            if tc.get("name") == "use_agent":
                                request = str(args.get("request") or text)
                            elif tc.get("name") == "set_language":
                                new_lang = str(args.get("language") or "")
                break
            except Exception as exc:  # noqa: BLE001 — the full agent is the safety net
                if variant and not spoken:
                    log.info("[voice] model rejected %s, trying the next option: %s", variant, exc)
                    continue
                log.warning("[voice] fast path failed, using the full agent: %s", exc)
                if spoken:
                    return
                request, failed = text, True
                break
        if new_lang and state.set(new_lang):
            say = _LANG_SWITCHED[state.code]
            history.append((text, say))
            yield say
            return
        if request is None:
            history.append((text, spoken.strip()))
            return
        if not spoken.strip() and not failed:
            yield _ESCALATE_SAY[state.code]
        answer = ""
        suffix = f" (Responda em {_LANG_NAME[state.code]}, em frases curtas para serem faladas.)"
        async for d in full_llm(request + suffix):
            answer += d
            yield d
        history.append((text, answer.strip() or spoken.strip()))

    return llm
