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

TURN_BUDGET_SECS = 25.0  # an escalated agent turn longer than this is abandoned
TOO_SLOW = "Isso está demorando mais do que eu esperava. Tenta de novo ou olha na tela."
NEEDS_SCREEN = "Preciso da sua confirmação na tela. "


def make_stt() -> Stt:
    async def stt(pcm: bytes, rate: int) -> str:
        from ..i18n import account_language
        from ..multimodal import transcribe_bytes

        # The account language is the best prior for short utterances (config still wins). The worker
        # keeps the core code ("pt-BR"); Whisper wants the ISO 639-1 primary subtag ("pt").
        lang = (account_language() or "").split("-")[0].lower() or None
        return await transcribe_bytes(pcm_to_wav(pcm, rate), "audio/wav", language=lang, realtime=True)

    return stt


def make_tts(rate: int, lang: str | None = None) -> Tts:
    """``lang`` (ISO 639-1) pins the voice for the whole call."""

    async def tts(sentence: str) -> bytes:
        from ..tts import TTSError, synthesize

        result = await synthesize(sentence, lang=lang)
        if not result.audio:
            raise TTSError("TTS engine returned no audio (client-side rendering)")
        pcm, src = wav_to_pcm(result.audio)
        return resample_pcm16(pcm, src, rate)

    return tts


def make_llm(
    *, agent: Any, store: Any, tracker: Any, session: Any, model_id: str = ""
) -> Llm:
    """One spoken turn = one chat turn on ``session``; yields assistant text deltas."""

    async def llm(text: str) -> AsyncIterator[str]:
        from ..server.services.chat_turn_runner import cancel_running_turn
        from ..server.services.turn_launcher import launch_turn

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
        try:
            # launch_turn reset the replay buffer for this turn, so subscribing after
            # it loses nothing.
            it = store.subscribe_with_replay(session.id, client="voice").__aiter__()
            deadline = time.monotonic() + TURN_BUDGET_SECS
            while True:
                try:
                    ev = await asyncio.wait_for(
                        it.__anext__(), max(0.1, deadline - time.monotonic())
                    )
                except StopAsyncIteration:
                    return
                except asyncio.TimeoutError:
                    # The agent is looping on tools: a voice call cannot wait on that.
                    log.warning("[voice] agent turn exceeded %ss, giving up", TURN_BUDGET_SECS)
                    yield TOO_SLOW
                    return
                if ev.kind == "delta":
                    chunk = ev.data.get("text") or ""
                    if chunk:
                        yield chunk
                elif ev.kind == "user_request":
                    # HITL cannot be answered by voice; say so, keep waiting.
                    yield NEEDS_SCREEN
                elif ev.kind == "error":
                    raise RuntimeError(str(ev.data.get("message") or ev.data.get("error") or "error"))
                elif ev.kind == "turn_settled":
                    finished = True
                    return
        finally:
            if not finished:
                # barge-in / disconnect: stop the model instead of letting it run on
                cancel_running_turn(session.id)

    return llm


_FAST_PROMPT = {
    "pt": (
        "Você é a voz do assistente do usuário numa ligação. Responda em português do Brasil, "
        "em frases curtas e naturais, sem markdown, listas, URLs ou emoji (no máximo três "
        "frases). Conversa, explicações e perguntas de conhecimento geral: responda direto. "
        "Se precisar de dados do usuário ou ações (agenda, arquivos, notas, tarefas, web, "
        "qualquer ferramenta), chame use_agent com o pedido completo, sem inventar nada."
    ),
    "en": (
        "You are the voice of the user's assistant on a live call. Answer in short, natural "
        "spoken sentences, no markdown, lists, URLs or emoji (three sentences at most). "
        "Conversation, explanations and general knowledge: answer directly. If you need the "
        "user's data or an action (calendar, files, notes, tasks, web, any tool), call "
        "use_agent with the complete request, and never make anything up."
    ),
}
_ESCALATE_SAY = {"pt": "Vou verificar. ", "en": "Let me check. "}
_NO_THINK = {
    "thinking": {"type": "disabled"},
    "enable_thinking": False,
    "chat_template_kwargs": {"enable_thinking": False},
}


def make_fast_llm(*, agent: Any, full_llm: Llm, lang: str = "en", model: str = "") -> Llm:
    """Fast path: one streaming model call without tools, escalating to the full agent turn.

    The tool-calling agent loop costs several model round-trips (seconds) before the first
    word. Most spoken turns do not need it, so this answers directly from a short prompt and
    recent spoken history. When the model decides it needs data or actions it calls the single
    ``use_agent`` tool and the request runs through ``full_llm`` (the real agent turn).
    Any failure falls back to ``full_llm``.
    """
    import inspect

    lang = lang if lang in _FAST_PROMPT else "en"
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
        msgs = [ChatMessage(role=Role.SYSTEM, content=_FAST_PROMPT[lang])]
        for u, a in history[-6:]:
            msgs.append(ChatMessage(role=Role.USER, content=u))
            msgs.append(ChatMessage(role=Role.ASSISTANT, content=a))
        msgs.append(ChatMessage(role=Role.USER, content=text))
        spec = ToolSpec(
            name="use_agent",
            description=(
                "Hand the request to the full agent (calendar, files, notes, tasks, web, any "
                "tool). Use it whenever real data or an action is needed."
            ),
            parameters={
                "type": "object",
                "properties": {"request": {"type": "string", "description": "complete request"}},
                "required": ["request"],
            },
        )
        kwargs: dict[str, Any] = {"tools": [spec], "model": upstream, "max_tokens": 1500}
        if "extra_payload" in inspect.signature(provider.chat_stream).parameters:
            kwargs["extra_payload"] = _NO_THINK
        spoken = ""
        request: str | None = None
        failed = False
        for attempt in (0, 1):
            try:
                async for ev in provider.chat_stream(msgs, **kwargs):
                    kind = ev.get("type")
                    if kind == "delta" and ev.get("text"):
                        spoken += ev["text"]
                        yield ev["text"]
                    elif kind == "finish":
                        for tc in ev.get("tool_calls") or []:
                            if tc.get("name") == "use_agent":
                                args = tc.get("arguments") or {}
                                request = str(args.get("request") or text)
                break
            except Exception as exc:  # noqa: BLE001 — the full agent is the safety net
                if attempt == 0 and not spoken and kwargs.pop("extra_payload", None):
                    # Some models always think and reject the "thinking off" switch: retry plain.
                    log.info("[voice] model rejected thinking=off, retrying plain: %s", exc)
                    continue
                log.warning("[voice] fast path failed, using the full agent: %s", exc)
                if spoken:
                    return
                request, failed = text, True
                break
        if request is None:
            history.append((text, spoken.strip()))
            return
        if not spoken.strip() and not failed:
            yield _ESCALATE_SAY[lang]
        answer = ""
        async for d in full_llm(request):
            answer += d
            yield d
        history.append((text, answer.strip() or spoken.strip()))

    return llm
