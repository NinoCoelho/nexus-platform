"""Detector de chamadas idênticas repetidas (loop de modelo pequeno)."""

import pytest
from loom.tools import ToolRegistry, ToolResult

from platform_core.agent.llm.types import ChatMessage, Role, ToolCall
from platform_core.agent.loop.repeat_guard import (
    STOP_AT,
    WARN_AT,
    fold_repeated_tool_pairs,
    install_repeat_guard,
)


def _registry(fn):
    reg = ToolRegistry()

    async def dispatch(name, args):
        return fn(name, args)

    reg.dispatch = dispatch  # type: ignore[method-assign]
    return reg


async def test_warn_then_stop_on_identical_calls():
    reg = _registry(lambda n, a: ToolResult(text="a\n1\n"))
    install_repeat_guard(reg)
    outs = [await reg.dispatch("vault_read", {"path": "x"}) for _ in range(STOP_AT)]
    assert all("aviso do sistema" not in o.text for o in outs[: WARN_AT - 1])
    assert "aviso do sistema" in outs[WARN_AT - 1].text
    assert outs[WARN_AT - 1].text.startswith("a\n1\n") and not outs[WARN_AT - 1].is_error
    assert outs[STOP_AT - 1].is_error and "Pare de chamar tools" in outs[STOP_AT - 1].text


async def test_different_args_or_results_reset_streak():
    n = {"i": 0}

    def fn(name, args):
        n["i"] += 1
        return ToolResult(text=f"r{n['i']}")  # resultado muda a cada chamada

    reg = _registry(fn)
    install_repeat_guard(reg)
    for _ in range(STOP_AT + 2):
        out = await reg.dispatch("delegate_status", {"job_id": "1"})
        assert "aviso do sistema" not in out.text and not out.is_error


async def test_other_call_in_between_resets():
    reg = _registry(lambda n, a: ToolResult(text="same"))
    install_repeat_guard(reg)
    for _ in range(WARN_AT - 1):
        await reg.dispatch("a", {})
    await reg.dispatch("b", {})
    out = await reg.dispatch("a", {})
    assert "aviso do sistema" not in out.text


def _pair(i, name="vault_read", args=None, result="a\n1\n", text=None):
    args = args or {"path": "inbox/dummy.csv"}
    return [
        ChatMessage(role=Role.ASSISTANT, content=text,
                    tool_calls=[ToolCall(id=f"c{i}", name=name, arguments=args)]),
        ChatMessage(role=Role.TOOL, content=result, tool_call_id=f"c{i}", name=name),
    ]


def test_fold_collapses_identical_run_and_annotates():
    msgs = [ChatMessage(role=Role.USER, content="oi")]
    for i in range(10):
        msgs += _pair(i, text="plano" if i == 0 else None)
    msgs.append(ChatMessage(role=Role.USER, content="loop?"))
    out = fold_repeated_tool_pairs(msgs)
    assert len(out) == 4  # user, assistant, tool, user
    assert out[1].content == "plano"
    assert "repetida 10x" in out[2].content and out[2].content.startswith("a\n1\n")


def test_fold_keeps_short_runs_and_different_pairs():
    msgs = _pair(0) + _pair(1) + _pair(2, args={"path": "outro"}) + _pair(3, result="x")
    assert fold_repeated_tool_pairs(msgs) is msgs


def test_fold_does_not_swallow_pair_with_assistant_text():
    msgs = _pair(0) + _pair(1) + _pair(2, text="mudei de ideia") + _pair(3)
    out = fold_repeated_tool_pairs(msgs)
    assert out is msgs


async def test_stop_removes_tools_for_rest_of_turn_and_new_turn_restores():
    from loom.types import ToolSpec

    from platform_core.agent.context import CURRENT_SESSION_ID
    from platform_core.agent.loop.repeat_guard import reset_turn

    reg = _registry(lambda n, a: ToolResult(text="same"))
    reg.specs = lambda: [ToolSpec(name="a", description="", parameters={})]  # type: ignore[method-assign]
    install_repeat_guard(reg)
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        for _ in range(STOP_AT - 1):
            await reg.dispatch("a", {})
        assert len(reg.specs()) == 1  # ainda não travou
        await reg.dispatch("a", {})
        assert reg.specs() == []  # hard-stop: sem tools -> só resposta em texto
        # outra sessão não é afetada
        CURRENT_SESSION_ID.set("s2")
        assert len(reg.specs()) == 1
        CURRENT_SESSION_ID.set("s1")
        reset_turn("s1")  # novo turno do usuário
        assert len(reg.specs()) == 1
        await reg.dispatch("a", {})  # mesma chamada, mesmo resultado: trava de novo
        assert reg.specs() == []
    finally:
        CURRENT_SESSION_ID.reset(tok)


async def test_changed_result_after_reset_does_not_retrip():
    from platform_core.agent.context import CURRENT_SESSION_ID
    from platform_core.agent.loop.repeat_guard import reset_turn

    state = {"v": "x"}
    reg = _registry(lambda n, a: ToolResult(text=state["v"]))
    reg.specs = lambda: [object()]  # type: ignore[method-assign]
    install_repeat_guard(reg)
    tok = CURRENT_SESSION_ID.set("s9")
    try:
        for _ in range(STOP_AT):
            await reg.dispatch("a", {})
        assert reg.specs() == []
        reset_turn("s9")
        state["v"] = "y"  # a causa externa foi corrigida
        await reg.dispatch("a", {})
        assert len(reg.specs()) == 1
    finally:
        CURRENT_SESSION_ID.reset(tok)


async def test_notify_user_streak_warns_then_stops_even_with_different_text():
    from platform_core.agent.loop.repeat_guard import STATUS_STOP_AT, STATUS_WARN_AT

    reg = _registry(lambda n, a: ToolResult(text='{"ok": true}'))
    install_repeat_guard(reg)
    outs = [
        await reg.dispatch("notify_user", {"message": f"Consultando {i}"})
        for i in range(STATUS_STOP_AT)
    ]
    assert "aviso do sistema" not in outs[STATUS_WARN_AT - 2].text
    assert "aviso do sistema" in outs[STATUS_WARN_AT - 1].text
    assert outs[-1].is_error and "loop de status" in outs[-1].text
    assert reg.specs() == []


async def test_real_tool_between_notifies_resets_status_streak():
    from platform_core.agent.loop.repeat_guard import STATUS_STOP_AT

    reg = _registry(lambda n, a: ToolResult(text=f"{n}:{a}"))
    install_repeat_guard(reg)
    for i in range(STATUS_STOP_AT * 2):
        name = "bot_config" if i % 3 == 2 else "notify_user"
        out = await reg.dispatch(name, {"i": i})
        assert not out.is_error and "aviso do sistema" not in out.text
