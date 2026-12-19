# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""HITL ao atingir max_iterations: perguntar em vez de encerrar o turno."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from platform_core.agent.loop.agent import Agent


def _agent(answer, *, cap=3, ok=True, timed_out=False, raises=False):
    a = object.__new__(Agent)
    a._nexus_cfg = SimpleNamespace(agent=SimpleNamespace(max_limit_extensions=cap))
    calls = []

    async def invoke(args):
        calls.append(args)
        if raises:
            raise RuntimeError("boom")
        return SimpleNamespace(ok=ok, answer=answer, timed_out=timed_out)

    a._handlers = SimpleNamespace(ask_user=SimpleNamespace(invoke=invoke))
    return a, calls


def _st(interactive=True, used=0):
    return SimpleNamespace(
        session_id="s1",
        limit_extensions_used=used,
        drain_pending_inputs=(lambda: []) if interactive else None,
    )


def run(a, st):
    return asyncio.run(a._ask_continue_after_limit(st, 32))


def test_continue_grants_extension():
    a, calls = _agent("Continuar")
    st = _st()
    assert run(a, st) is True
    assert st.limit_extensions_used == 1
    assert calls[0]["kind"] == "choice"


def test_stop_timeout_error_end_turn():
    assert run(*(_agent("Parar")[0], _st())) is False
    assert run(*(_agent("__timeout__", timed_out=True)[0], _st())) is False
    assert run(*(_agent(None, ok=False)[0], _st())) is False
    assert run(*(_agent("x", raises=True)[0], _st())) is False


def test_cap_and_disable_and_headless():
    a, calls = _agent("Continuar", cap=1)
    assert run(a, _st(used=1)) is False and not calls
    a, calls = _agent("Continuar", cap=0)
    assert run(a, _st()) is False and not calls
    a, calls = _agent("Continuar")
    assert run(a, _st(interactive=False)) is False and not calls


def test_prompt_and_choices_follow_language(monkeypatch):
    from platform_core import i18n

    for lang, cont in (("pt-BR", "Continuar"), ("en", "Continue"), ("es", "Continuar")):
        monkeypatch.setattr(i18n, "current_language", lambda lang=lang: lang)
        a, calls = _agent(cont)
        assert run(a, _st()) is True
        assert cont in calls[0]["choices"]
        assert "32" in calls[0]["prompt"]
    assert "32-iteration" in i18n.t("limit.prompt", "en", iterations=32)
