"""Satellite quick chat: read-only allowlist, session-owned, tiny prompt, economy model."""
import asyncio

from platform_core.agent import prompt_builder
from platform_core.agent.context import QUICK_CONTEXT, QUICK_TOOLS, allowed_tools_for_context
from platform_core.agent.mode_policy import MUTATING, READ_ONLY
from platform_core.server.routes.chat_stream_request import (
    QUICK_MODEL,
    resolve_model_id,
    resolve_surface,
)
from platform_core.server.schemas import ChatRequest


def _req(**kw) -> ChatRequest:
    return ChatRequest(message="hi", **kw)


def test_surface_stamps_quick_context_on_new_sessions_only():
    assert resolve_surface(_req(surface="satellite-quick")) == ("satellite-quick", QUICK_CONTEXT)
    assert resolve_surface(_req(surface="satellite-quick", session_id="s")) == (
        "satellite-quick",
        None,
    )


def test_allowlist_belongs_to_the_session_context():
    assert allowed_tools_for_context(QUICK_CONTEXT) == QUICK_TOOLS
    assert allowed_tools_for_context("Satellite point & chat") is None
    assert allowed_tools_for_context(None) is None


def test_quick_tools_have_no_acting_tools():
    forbidden = {"terminal", "http_call", "bot_consult", "filesystem", "desktop_observe", "browser"}
    assert not (QUICK_TOOLS & forbidden)
    # everything except the documented OCR sidecar write is a read-only tool
    for name in QUICK_TOOLS - {"ocr_image"}:
        assert name in READ_ONLY, name
        assert name not in MUTATING, name


def test_quick_model_is_forced_server_side():
    store = object()
    forced = asyncio.run(resolve_model_id(_req(model="gpt-big"), store, None, quick=True))
    assert forced == QUICK_MODEL == "strategy:economy"
    kept = asyncio.run(resolve_model_id(_req(model="gpt-big"), store, None))
    assert kept == "gpt-big"


def test_quick_prompt_is_small_and_lists_bots(monkeypatch):
    monkeypatch.setattr(
        prompt_builder,
        "_roster_entries",
        lambda limit=100: [f"- @bot{i} Name{i} — does thing {i}" for i in range(limit)],
    )
    text = prompt_builder.quick_chat_prompt("pt-BR")
    assert "<suggestions>" in text and "Portuguese" in text
    assert text.count("- @bot") == prompt_builder.QUICK_CHAT_MAX_BOTS
    assert len(text) < 4000


def test_allowlist_is_enforced_at_dispatch_not_only_advertised():
    from loom.tools import ToolResult

    from platform_core.agent.allowlist_guard import install_allowlist_guard
    from platform_core.agent.context import ALLOWED_TOOLS

    calls = []

    class Reg:
        async def dispatch(self, name, args):
            calls.append(name)
            return ToolResult(text="ran")

    reg = Reg()
    install_allowlist_guard(reg)

    async def go():
        tok = ALLOWED_TOOLS.set(QUICK_TOOLS)
        try:
            return (await reg.dispatch("terminal", {}), await reg.dispatch("web_search", {}))
        finally:
            ALLOWED_TOOLS.reset(tok)

    bad, ok = asyncio.run(go())
    assert bad.is_error and "not available" in bad.text
    assert ok.text == "ran" and calls == ["web_search"]
    # unrestricted turns are untouched
    assert asyncio.run(reg.dispatch("terminal", {})).text == "ran"


def test_small_allowlist_is_advertised_whole(monkeypatch):
    from platform_core.agent import tool_discovery as td
    from platform_core.agent.context import ALLOWED_TOOLS

    class H:  # registry stand-in
        _handlers = {n: object() for n in list(QUICK_TOOLS) + ["terminal", "tool_search"]}

    monkeypatch.setattr(td, "_INSTALLED_REGISTRY", H())
    tok = ALLOWED_TOOLS.set(QUICK_TOOLS)
    try:
        assert td._advertised_names() == set(QUICK_TOOLS)
    finally:
        ALLOWED_TOOLS.reset(tok)


def test_stale_session_never_runs_quick_surface_as_full_agent():
    from types import SimpleNamespace

    from platform_core.server.routes.chat_stream import ensure_quick_session

    fresh = SimpleNamespace(id="new", context=QUICK_CONTEXT)
    calls = []

    class Store:
        def get_or_create(self, sid, context=None, project_id=None):
            calls.append((sid, context, project_id))
            return fresh

    quick = SimpleNamespace(id="q", context=QUICK_CONTEXT)
    assert ensure_quick_session(Store(), quick, QUICK_CONTEXT) is quick
    assert calls == []
    for ctx in (None, "", "Dispatched from vault file"):
        stale = SimpleNamespace(id="old", context=ctx)
        assert ensure_quick_session(Store(), stale, QUICK_CONTEXT) is fresh
    assert calls[0] == (None, QUICK_CONTEXT, None)
