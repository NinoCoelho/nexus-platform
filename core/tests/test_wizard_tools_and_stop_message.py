"""Wizard de dashboard sem tools alheias; corte do loom com mensagem útil."""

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
