# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dashboard wizard without foreign tools; loom cut-off with a useful message."""

from platform_core.agent.context import (
    WIZARD_TOOLS,
    allowed_tools_for_context,
)
from platform_core.agent.loop.stream_translator import StreamTranslator

_STUCK = (
    "[stopped: model repeated the same failing tool call 3 times in a row]"
)


def test_wizard_context_is_restricted_and_others_are_not():
    assert allowed_tools_for_context("Dashboard wizard: apps/x#widget") == WIZARD_TOOLS
    assert "notify_user" not in WIZARD_TOOLS
    assert allowed_tools_for_context("qualquer outra") is None
    assert allowed_tools_for_context(None) is None


def _translator():
    return StreamTranslator(
        on_event=lambda *_: None,
        reasoning=None,
        adapter=None,
        history_snapshot=[],
        user_msg_content="oi",
    )


def test_stuck_message_names_tool_and_last_result():
    t = _translator()
    t.last_result_name = "datatable_manage"
    t.last_result_text = '{"ok": false, "error": "`path` is required"}'
    out = t.translate({"delta": _STUCK}, "content_delta")
    text = out[0]["text"]
    assert "datatable_manage" in text and "`path` is required" in text
    assert "[stopped:" not in text and t.full_text == text


def test_regular_delta_untouched():
    out = _translator().translate({"delta": "olá"}, "content_delta")
    assert out == [{"type": "delta", "text": "olá"}]


def test_parallel_batch_keeps_every_result_after_sanitize():
    """Loom runs a batch sequentially (start→result per call) and the agent
    resets the iteration after each result; the 2nd call must not open an
    empty assistant message that orphans its result."""
    import loom.types as lt

    from platform_core.agent.loop.agent import _sanitize_loom_tool_pairs

    t = _translator()
    t._reasoning = type("R", (), {"capture": lambda self, a: None})()
    names = ["notify_user", "vault_search"]
    for i, n in enumerate(names):
        t.translate({"index": i, "id": f"c{i}", "name": n, "arguments_delta": "{}"}, "tool_call_delta")
    for i, n in enumerate(names):
        t.translate({"name": n, "arguments": "{}", "tool_call_id": f"c{i}"}, "tool_exec_start")
        t.working_messages.append(
            lt.ChatMessage(role=lt.Role.TOOL, content=f"REAL {n}", tool_call_id=f"c{i}", name=n)
        )
        t.reset_iteration()  # what Agent._handle_tool_exec_result does
    msgs = _sanitize_loom_tool_pairs(t.working_messages)
    assert msgs is t.working_messages  # no repair needed
    assert [m.role for m in msgs] == [lt.Role.ASSISTANT, lt.Role.TOOL, lt.Role.TOOL]
    assert all("unavailable" not in (m.content or "") for m in msgs)
