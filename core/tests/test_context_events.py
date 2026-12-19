# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Contrato de contexto do core: overlay do gateway, eventos SSE `context` e
`compacted`, journal do truncate, clear-context (corrida, redação, recall).

Roda sobre `platform_core` (o core novo); os testes herdados de `tests_nexus`
cobrem o motor legado e não são tocados.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import pytest_asyncio

import platform_core.config_file as config_file
import platform_core.home as home
from platform_core.agent.llm import ChatMessage, ChatResponse, LLMProvider, Role, StopReason, ToolSpec
from platform_core.agent.loop import Agent, parts_index
from platform_core.server.app import create_app
from platform_core.server.session_store import SessionStore
from platform_core.server.settings import SettingsStore
from platform_core.skills.registry import SkillRegistry
from platform_core.tools import history_recall_tool


def _recall(args: dict) -> dict:
    return json.loads(history_recall_tool.handle_history_recall(args))


# ── 1. overlay NEXUS_LLM_* ───────────────────────────────────────────────────


@pytest.fixture()
def cfg_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home.set_user_home(tmp_path)
    monkeypatch.setattr(config_file, "CONFIG_PATH", tmp_path / "config.toml")
    config_file._config_cache.clear()
    for k in ("NEXUS_LLM_BASE_URL", "NEXUS_LLM_API_KEY", "NEXUS_LLM_MODEL",
              "NEXUS_LLM_CONTEXT_WINDOW", "NEXUS_LLM_TAGS"):
        monkeypatch.delenv(k, raising=False)
    yield tmp_path
    home.set_user_home(None)


def _gateway_env(mp: pytest.MonkeyPatch, **extra: str) -> None:
    mp.setenv("NEXUS_LLM_BASE_URL", "http://gw/v1")
    mp.setenv("NEXUS_LLM_API_KEY", "k-test")
    mp.setenv("NEXUS_LLM_MODEL", "auto")
    for k, v in extra.items():
        mp.setenv(k, v)


def _env_entry(cfg: Any) -> Any:
    return next(m for m in cfg.models if m.id == "_env/default")


def test_env_overlay_window_and_tags(cfg_home, monkeypatch) -> None:
    from platform_core.providers.catalog import capabilities_for_model_name

    _gateway_env(monkeypatch, NEXUS_LLM_CONTEXT_WINDOW="200000", NEXUS_LLM_TAGS="vision, tools")
    entry = _env_entry(config_file.apply_env_overlay(config_file.default_config()))
    assert entry.context_window == 200000
    assert "vision" in entry.tags and "env" in entry.tags
    # a resolução de capacidades enxerga as tags do overlay para o modelo "auto"
    assert "vision" in capabilities_for_model_name("auto")


@pytest.mark.parametrize("raw", ["", "abc", "0", "-5"])
def test_env_overlay_ignores_invalid_window(cfg_home, monkeypatch, raw: str) -> None:
    _gateway_env(monkeypatch, NEXUS_LLM_CONTEXT_WINDOW=raw)
    entry = _env_entry(config_file.apply_env_overlay(config_file.default_config()))
    assert entry.context_window == 0


def test_env_overlay_without_tags_is_not_vision(cfg_home, monkeypatch) -> None:
    from platform_core.providers.catalog import capabilities_for_model_name

    _gateway_env(monkeypatch)
    assert "vision" not in capabilities_for_model_name("auto")


# ── fixture do app (stores isolados) ─────────────────────────────────────────

_NOTE = "## Session Memory\n\n- **Topics:** quarterly planning"


class _Provider(LLMProvider):
    """Summarizer stub; ``gate`` (se houver) segura a chamada até ser liberada."""

    def __init__(self, text: str = _NOTE, gate: asyncio.Event | None = None) -> None:
        self.text = text
        self.gate = gate
        self.seen: list[str] = []

    async def chat(self, messages: list[ChatMessage], *, tools: list[ToolSpec] | None = None,
                   model: str | None = None, max_tokens: int | None = None) -> ChatResponse:
        self.seen.append("\n".join(str(m.content) for m in messages))
        if self.gate is not None:
            await self.gate.wait()
        return ChatResponse(content=self.text, stop_reason=StopReason.STOP)


@pytest_asyncio.fixture
async def env(cfg_home: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict]:
    monkeypatch.setenv("NEXUS_SKIP_LOCAL_LLM_RESTART", "1")
    monkeypatch.setenv("NEXUS_DISABLE_VAULT_WATCH", "1")
    sessions = SessionStore(db_path=cfg_home / "sessions.sqlite")
    settings = SettingsStore(path=cfg_home / "settings.json")
    registry = SkillRegistry(cfg_home / "skills")
    # recall / índice de partes apontam para ESTE store
    monkeypatch.setattr(history_recall_tool, "_STORE_REF", sessions)
    monkeypatch.setattr(parts_index, "_STORE_REF", sessions)
    monkeypatch.setattr(parts_index, "_backfill_done", False)

    def _build(provider: LLMProvider) -> httpx.AsyncClient:
        agent = Agent(provider=provider, registry=registry)
        app = create_app(agent=agent, registry=registry, sessions=sessions, settings_store=settings)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async with _build(_Provider()) as ac:
        yield {"ac": ac, "sessions": sessions, "build": _build, "home": cfg_home}
    parts_index.set_parts_store(None)
    history_recall_tool.set_session_store(None)


def _msgs(*texts: str) -> list[ChatMessage]:
    out: list[ChatMessage] = []
    for i, t in enumerate(texts):
        out.append(ChatMessage(role=Role.USER if i % 2 == 0 else Role.ASSISTANT, content=t))
    return out


# ── 2. evento `context` == /usage ────────────────────────────────────────────


async def test_context_event_matches_usage(env) -> None:
    from platform_core.server.services.context_usage import build_context_event

    ac, sessions = env["ac"], env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("olá " * 400, "resposta " * 300, "mais " * 200))
    sessions.bump_usage(s.id, model="auto", input_tokens=10, output_tokens=5, tool_calls=0)

    usage = (await ac.get(f"/sessions/{s.id}/usage")).json()
    ev = await build_context_event(sessions, s.id)
    assert ev is not None and ev["type"] == "context" and ev["session_id"] == s.id
    assert ev["estimated_context_tokens"] == usage["estimated_context_tokens"] > 0
    assert ev["context_window_tokens"] == usage["context_window_tokens"]
    assert ev["pct"] == usage["context_pct"]
    assert ev["zone"] == usage["context_zone"]


async def test_usage_window_from_gateway_env(env, monkeypatch) -> None:
    _gateway_env(monkeypatch, NEXUS_LLM_CONTEXT_WINDOW="123456")
    ac, sessions = env["ac"], env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("oi"))
    sessions.bump_usage(s.id, model="auto", input_tokens=1, output_tokens=1, tool_calls=0)
    usage = (await ac.get(f"/sessions/{s.id}/usage")).json()
    assert usage["context_window_tokens"] == 123456


# ── runner: `compacted` + `context` no bus; `context` no fim do turno ────────


async def test_runner_publishes_compacted_then_context_and_end_of_turn(env) -> None:
    from platform_core.server.services.chat_turn_runner import ChatTurnRunner

    sessions = env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("a " * 50, "b " * 50))
    published: list[tuple[str, dict]] = []
    orig = sessions.publish
    sessions.publish = lambda sid, ev: (published.append((ev.kind, ev.data)), orig(sid, ev))[1]  # type: ignore[method-assign]

    async def _stream(*_a: Any, **_k: Any):
        yield {"type": "compacted", "session_id": s.id, "kind": "soft", "messages_before": 9,
               "messages_after": 3, "archived": True, "at": "2026-12-14T00:00:00+00:00",
               "tokens_after": 777}
        yield {"type": "done", "reply": "ok", "messages": [], "usage": {}}

    runner = ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=_stream),  # type: ignore[arg-type]
        store=sessions, session_id=s.id, message="oi", context="", model_id="",
        pre_turn_history=[], attachment_parts=None, resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job", publish_job_event=None,
    )
    await runner.start()

    kinds = [k for k, _ in published]
    assert kinds.index("compacted") < kinds.index("context")
    comp = next(d for k, d in published if k == "compacted")
    assert set(comp) == {"type", "session_id", "kind", "messages_before",
                         "messages_after", "archived", "at"}  # sem o detalhe interno
    ctxs = [d for k, d in published if k == "context"]
    assert ctxs[0]["estimated_context_tokens"] == 777  # pós-compactação, antes de persistir
    assert len(ctxs) == 2  # após a compactação + fim de turno
    assert kinds.index("done") < len(kinds) - 1 - kinds[::-1].index("context") < kinds.index("turn_settled")


# ── 3. `compacted` na compactação forçada ────────────────────────────────────


async def test_forced_compaction_emits_compacted_notice(env) -> None:
    from platform_core.agent.context import drain_turn_notices, reset_turn_notices
    from platform_core.agent.loop.compact import compact_and_summarize

    sid = env["sessions"].create().id
    history = _msgs(*[("palavra " * 120) + str(i) for i in range(40)])
    reset_turn_notices()
    new, report = await compact_and_summarize(
        history, context_window=8_000, session_id=sid, model_id="m",
        provider=_Provider("resumo"), strategy="aggressive", event_kind="soft",
    )
    (ev,) = drain_turn_notices()
    assert ev["type"] == "compacted" and ev["session_id"] == sid
    assert ev["kind"] in ("soft", "hard")
    assert ev["messages_before"] == 40 and ev["messages_after"] == len(new) < 40
    assert ev["archived"] is True and ev["at"]
    assert drain_turn_notices() == []


async def test_no_notice_outside_a_turn_or_without_kind(env) -> None:
    from platform_core.agent.context import drain_turn_notices, reset_turn_notices
    from platform_core.agent.loop.compact import compact_and_summarize

    history = _msgs(*[("palavra " * 120) for _ in range(40)])
    reset_turn_notices()
    await compact_and_summarize(history, context_window=8_000, strategy="aggressive")
    assert drain_turn_notices() == []  # sem event_kind: sem aviso


# ── 4. truncate journala o que remove ────────────────────────────────────────


async def test_truncate_journals_removed_messages(env) -> None:
    ac, sessions = env["ac"], env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("fica aqui", "tambem fica", "zebracornio some", "resposta xylofone"))
    res = await ac.patch(f"/sessions/{s.id}/truncate", json={"before_seq": 2})
    assert res.status_code == 204
    assert len(sessions.get(s.id).history) == 2

    hit = _recall({"action": "search", "query": "zebracornio"})
    refs = [r["ref"] for r in hit["results"] if r["ref"].startswith("part:")]
    assert refs, hit
    got = _recall({"action": "get", "ref": refs[0]})
    assert got["ok"] and "zebracornio" in got["content"]


# ── 5a. corrida do clear-context ─────────────────────────────────────────────


async def test_clear_context_marks_session_and_refuses_turns(env) -> None:
    from platform_core.server.services.chat_turn_runner import is_clearing

    sessions = env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("vamos planejar", "ok", "outro assunto"))
    gate = asyncio.Event()
    async with env["build"](_Provider(gate=gate)) as ac:
        clear = asyncio.create_task(ac.post(f"/sessions/{s.id}/clear-context"))
        for _ in range(200):  # espera o summarizer travar no gate
            if is_clearing(s.id):
                break
            await asyncio.sleep(0.01)
        assert is_clearing(s.id)

        # um segundo clear e um turno novo são recusados com 409/session_clearing
        again = await ac.post(f"/sessions/{s.id}/clear-context")
        assert again.status_code == 409
        assert again.json()["detail"]["reason"] == "session_clearing"
        turn = await ac.post("/chat/stream", json={"message": "oi", "session_id": s.id})
        assert turn.status_code == 409
        assert turn.json()["detail"]["reason"] == "session_clearing"

        gate.set()
        res = await clear
    assert res.status_code == 200 and res.json()["rotated"] is True
    assert not is_clearing(s.id)  # sempre desmarca


async def test_clear_context_accepts_multipart_content(env) -> None:
    """Mensagem com content em lista (texto + imagem) não pode dar 500."""
    sessions = env["sessions"]
    s = sessions.create()
    from platform_core.agent.llm.types import ContentPart

    parts = [
        ContentPart(kind="text", text="olha essa imagem"),
        ContentPart(kind="image", vault_path="img.png", mime_type="image/png"),
    ]
    sessions.replace_history(
        s.id,
        [
            ChatMessage(role=Role.USER, content=parts),
            ChatMessage(role=Role.ASSISTANT, content="vi"),
        ],
    )
    async with env["build"](_Provider()) as ac:
        res = await ac.post(f"/sessions/{s.id}/clear-context")
    assert res.status_code == 200 and res.json()["rotated"] is True


async def test_clearing_mark_released_on_failure(env) -> None:
    from platform_core.server.services.chat_turn_runner import is_clearing

    sessions = env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("a", "b", "c"))

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("store down")

    sessions.create = _boom  # type: ignore[method-assign]
    with pytest.raises(Exception):
        await env["ac"].post(f"/sessions/{s.id}/clear-context")
    assert not is_clearing(s.id)


# ── 5b. redação ──────────────────────────────────────────────────────────────


def test_redact_secrets_masks_credentials_and_keys(monkeypatch) -> None:
    from platform_core.agent.loop.summarize import redact_secrets

    monkeypatch.setenv("NEXUS_PLATFORM_CRED_GITHUB", "hunter2-supersecret")
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_SHORT", "abc")  # < 6: não mascara
    text = (
        "token hunter2-supersecret e chave sk-abcdefghijklmnop1234 "
        "Authorization header: Bearer abcdef1234567890xyz "
        "gh ghp_abcdefghij1234567890 aws AKIAABCDEFGHIJKLMNOP abc"
    )
    out = redact_secrets(text)
    for leaked in ("hunter2-supersecret", "sk-abcdefghijklmnop1234", "abcdef1234567890xyz",
                   "ghp_abcdefghij1234567890", "AKIAABCDEFGHIJKLMNOP"):
        assert leaked not in out
    assert out.endswith(" abc")


async def test_clear_context_redacts_transcript_and_summary(env, monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_API", "cred-value-123456")
    sessions = env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs(
        "minha chave é sk-abcdefghijklmnop1234 e cred-value-123456", "anotado", "outro assunto"))
    provider = _Provider("nota com vazamento sk-zzzzzzzzzzzzzzzzzzzz e cred-value-123456")
    async with env["build"](provider) as ac:
        res = await ac.post(f"/sessions/{s.id}/clear-context")
    assert res.status_code == 200
    sent = "\n".join(provider.seen)
    assert "sk-abcdefghijklmnop1234" not in sent and "cred-value-123456" not in sent
    from platform_core.agent.loop.summarize import load_session_summary

    note = load_session_summary(res.json()["session_id"]) or ""
    assert "sk-zzzzzzzzzzzzzzzzzzzz" not in note and "cred-value-123456" not in note


# ── 5c. resumo achável pelo history_recall ───────────────────────────────────


async def test_clear_context_summary_is_searchable(env) -> None:
    sessions = env["sessions"]
    s = sessions.create()
    sessions.replace_history(s.id, _msgs("vamos planejar", "ok", "outro assunto"))
    async with env["build"](_Provider("## Memory\n\n- decidimos usar PostgreSQL xylofonico")) as ac:
        res = await ac.post(f"/sessions/{s.id}/clear-context")
    new_sid = res.json()["session_id"]

    hit = _recall({"action": "search", "query": "xylofonico"})
    mem = [r for r in hit["results"] if r["ref"] == f"memory:{new_sid}"]
    assert mem, hit
    got = _recall({"action": "get", "ref": f"memory:{new_sid}"})
    assert got["ok"] and "xylofonico" in got["content"]


def test_env_overlay_is_never_persisted_and_replaces_stale_copies(cfg_home, monkeypatch) -> None:
    """O overlay `_env` é efêmero: salvar não o grava, e cópias antigas (de um
    build que gravava) não sombreiam o modelo vivo do ambiente."""
    from platform_core.config_schema import ModelEntry

    _gateway_env(monkeypatch)
    cfg = config_file.default_config()
    cfg.models.append(ModelEntry(id="_env/default", provider="_env", model_name="glm-5.3-flash"))
    live = config_file.apply_env_overlay(cfg)
    env_models = [m for m in live.models if m.provider == "_env"]
    assert [m.model_name for m in env_models] == ["auto"]

    raw = config_file._cfg_to_dict(live)
    assert "_env" not in raw["providers"]
    assert all(m["provider"] != "_env" for m in raw["models"])
