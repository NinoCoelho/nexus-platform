# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal — step 2: satellite → server fallback policy.

* the destination card (options, with/without a paired computer);
* "wait for the computer" = pending queue, no sandbox;
* a refusal on the satellite NEVER falls through to the server;
* the destination is part of the operation (executed_on + switch notice);
* "don't ask again" applies only to the conversation.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from nexus_platform_worker.bridge import (
    APPROVE_WAIT,
    _annotate_destination,
    make_bridge_proxy,
)
from nexus_platform_worker.local_tools import (
    CHOICE_CANCEL,
    CHOICE_SERVER,
    CHOICE_SERVER_ALWAYS,
    CHOICE_WAIT,
    make_chat_approver,
)
from nexus_platform_server.security import sha256_hex

from test_terminal_sandbox import FakeSandbox, _dispatch, _serve, _user


async def _stop(server):
    server.should_exit = True
    await asyncio.sleep(0.1)


# --- gateway: card options --------------------------------------------------
async def test_options_without_paired_device_have_no_wait(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        app.state.platform.terminal_sandbox = FakeSandbox()
        err = (await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"}})).json()["error"]
        assert err["options"] == ["server", "cancel"] and err["device_name"] is None
    finally:
        await _stop(server)


async def test_options_with_paired_offline_device_offer_wait(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        app.state.platform.store.create_device("d1", uid, "Nino's MacBook", "satellite", sha256_hex("x"))
        app.state.platform.terminal_sandbox = FakeSandbox()
        err = (await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"}})).json()["error"]
        assert err["options"] == ["server", "wait", "cancel"]
        assert "Nino's MacBook is offline" in err["message"] and err["device_name"] == "Nino's MacBook"
        # a revoked device does not count as a "computer to wait for"
        app.state.platform.store.revoke_device("d1")
        err = (await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"}})).json()["error"]
        assert err["options"] == ["server", "cancel"]
    finally:
        await _stop(server)


async def test_wait_choice_parks_the_op_and_never_uses_the_sandbox(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "make deploy"},
                                   "on_offline": "park", "confirmed": True})
        assert r.status_code == 409 and r.json()["error"]["code"] == "device_offline"
        assert fake.execs == []
        queued = app.state.platform.store.queued_pending_ops_for_user(uid)
        assert len(queued) == 1 and queued[0]["tool"] == "terminal"
    finally:
        await _stop(server)


async def test_satellite_rejection_never_cascades_to_the_server(tmp_path: Path):
    """The user refused on the satellite: the result comes back as is; the sandbox
    is not a way around the refusal."""
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        hub = app.state.platform.relay_hub
        hub._user_of["dev-1"] = uid
        hub._conns["dev-1"] = SimpleNamespace()

        async def _send(ws, frame):
            call_id = json.loads(frame)["call_id"]
            hub._pending[call_id].set_result(
                {"ok": False, "call_id": call_id, "error": {"code": "rejected", "message": "user denied"}}
            )

        hub._send = _send  # type: ignore[method-assign]
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "rm -rf x"}, "confirmed": True})
        assert r.status_code == 200 and r.json()["ok"] is False
        assert r.json()["error"]["code"] == "rejected"
        assert fake.execs == []
    finally:
        await _stop(server)


# --- worker: the destination is part of the operation ---------------------------------
def test_annotate_marks_destination_and_warns_on_change():
    last: dict[str, str] = {}
    dev = json.dumps({"ok": True, "result": {"exit_code": 0, "stdout": "a"}})
    srv = json.dumps({"ok": True, "result": {"stdout": "b", "executed_on": {"kind": "server"}}})
    out1 = json.loads(_annotate_destination(dev, last, "s1"))
    assert out1["result"]["executed_on"] == {"kind": "device"} and "destination_changed" not in out1
    out2 = json.loads(_annotate_destination(srv, last, "s1"))
    ch = out2["destination_changed"]
    assert ch["from"] == "device" and ch["to"] == "server" and "SERVER SANDBOX" in ch["note"]
    out3 = json.loads(_annotate_destination(srv, last, "s1"))
    assert "destination_changed" not in out3  # same destination: no notice
    out4 = json.loads(_annotate_destination(dev, last, "s1"))
    assert out4["destination_changed"]["to"] == "device" and "COMPUTER" in out4["destination_changed"]["note"]
    # another conversation does not inherit the history
    assert "destination_changed" not in json.loads(_annotate_destination(srv, last, "s2"))


def test_annotate_leaves_errors_and_non_json_alone():
    last: dict[str, str] = {"s": "device"}
    bad = json.dumps({"ok": False, "error": {"code": "x"}})
    assert _annotate_destination(bad, last, "s") == bad
    assert _annotate_destination("texto", last, "s") == "texto"
    assert last == {"s": "device"}


async def test_proxy_marks_executed_on_server_end_to_end(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        app.state.platform.terminal_sandbox = FakeSandbox()
        proxy = make_bridge_proxy(f"http://127.0.0.1:{port}", "inst-tok", "terminal",
                                  approve=_always(None))
        first = json.loads(await proxy({"command": "ls"}))  # server (no satellite)
        assert first["result"]["executed_on"]["kind"] == "server"
        assert "destination_changed" not in first  # first command of the conversation
    finally:
        await _stop(server)


def _always(verdict):
    async def _a(info):
        return verdict

    return _a


async def test_proxy_wait_choice_returns_device_offline(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        proxy = make_bridge_proxy(f"http://127.0.0.1:{port}", "inst-tok", "terminal",
                                  approve=_always(APPROVE_WAIT))
        out = json.loads(await proxy({"command": "make deploy"}))
        assert out["ok"] is False and out["error"]["code"] == "device_offline"
        assert fake.execs == [] and len(app.state.platform.store.queued_pending_ops_for_user(uid)) == 1
    finally:
        await _stop(server)


# --- worker: destination card in the chat ------------------------------------------
class _FakeAskUser:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    async def invoke(self, args):
        self.calls.append(args)
        ans = self.answers.pop(0)
        if ans == "__parked__:r1":
            return SimpleNamespace(text=ans)
        if ans is None:
            return SimpleNamespace(text=json.dumps({"ok": True, "answer": "__timeout__", "timed_out": True}))
        return SimpleNamespace(text=json.dumps({"ok": True, "answer": ans, "timed_out": False}))


def _registry(answers):
    ask = _FakeAskUser(answers)
    return SimpleNamespace(_handlers={"ask_user": ask}), ask


@pytest.fixture(autouse=True)
def _lang_pt(monkeypatch):
    # the card labels follow the account language; these tests use pt-BR
    from platform_core import i18n

    monkeypatch.setattr(i18n, "_account_language", "pt-BR")


INFO = {"notice": "MacBook está offline. Vai rodar no SERVIDOR…", "command": "ls", "cwd": "/workspace",
        "options": ["server", "wait", "cancel"], "device_name": "MacBook"}


async def test_chat_approver_maps_every_choice():
    reg, ask = _registry([CHOICE_SERVER, CHOICE_WAIT, CHOICE_CANCEL, None, "__parked__:r1"])
    approve = make_chat_approver(reg)
    assert await approve(INFO) is None
    assert await approve(INFO) == APPROVE_WAIT
    cancelled = json.loads(await approve(INFO))
    assert cancelled["error"]["code"] == "denied" and "cancelado pelo usuário" in cancelled["error"]["message"]
    assert "tempo esgotado" in json.loads(await approve(INFO))["error"]["message"]
    assert await approve(INFO) == "__parked__:r1"  # the loop handles the sentinel
    first = ask.calls[0]
    assert first["kind"] == "choice" and "ls" in first["prompt"] and "SERVIDOR" in first["prompt"]
    assert first["choices"] == [CHOICE_SERVER, CHOICE_SERVER_ALWAYS, CHOICE_WAIT, CHOICE_CANCEL]


async def test_chat_approver_hides_wait_without_a_paired_device():
    reg, ask = _registry([CHOICE_SERVER])
    await make_chat_approver(reg)({**INFO, "options": ["server", "cancel"], "device_name": None})
    assert CHOICE_WAIT not in ask.calls[0]["choices"]


async def test_always_server_is_remembered_only_for_that_conversation():
    from platform_core.agent.context import CURRENT_SESSION_ID

    reg, ask = _registry([CHOICE_SERVER_ALWAYS, CHOICE_SERVER])
    approve = make_chat_approver(reg)
    tok = CURRENT_SESSION_ID.set("sess-A")
    try:
        assert await approve(INFO) is None and len(ask.calls) == 1
        assert await approve(INFO) is None and len(ask.calls) == 1  # remembered: did not ask
        CURRENT_SESSION_ID.set("sess-B")
        assert await approve(INFO) is None and len(ask.calls) == 2  # another conversation asks again
    finally:
        CURRENT_SESSION_ID.reset(tok)


# --- skills `runs_on: any|server` → server without asking ---------------------
async def test_runs_on_any_skips_the_card_and_runs_on_the_server(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "echo hi"},
                                   "skill_runs_on": "any"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert r.json()["result"]["executed_on"]["auto_confirmed"] == "skill_runs_on"
        assert len(fake.execs) == 1
        # `device` (or absent) still asks for confirmation
        for body in ({"skill_runs_on": "device"}, {}):
            r = await _dispatch(port, {"tool": "terminal", "args": {"command": "echo hi"}, **body})
            assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_required"
        assert len(fake.execs) == 1
    finally:
        await _stop(server)


async def test_runs_on_any_needs_the_plan_flag(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": False})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"},
                                   "skill_runs_on": "any"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "device_offline"
        assert fake.execs == []
    finally:
        await _stop(server)


async def test_runs_on_any_never_bypasses_a_satellite_refusal(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        hub = app.state.platform.relay_hub
        hub._user_of["dev-1"] = uid
        hub._conns["dev-1"] = SimpleNamespace()

        async def _send(ws, frame):
            call_id = json.loads(frame)["call_id"]
            hub._pending[call_id].set_result(
                {"ok": False, "call_id": call_id, "error": {"code": "rejected", "message": "no"}}
            )

        hub._send = _send  # type: ignore[method-assign]
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"},
                                   "skill_runs_on": "any"})
        assert r.json()["error"]["code"] == "rejected" and fake.execs == []
    finally:
        await _stop(server)


async def test_worker_sends_skill_runs_on_in_the_body_not_args(monkeypatch):
    from platform_core.skills import active as active_skill

    sent: list[dict] = []

    class _Client:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, headers=None, json=None):
            sent.append(json)
            return httpx.Response(200, text='{"ok": true, "result": {}}')

    monkeypatch.setattr("nexus_platform_worker.bridge.httpx.AsyncClient", _Client)
    monkeypatch.setattr("nexus_platform_worker.bridge._session_id", lambda: "s-1")
    proxy = make_bridge_proxy("http://gw", "tok", "terminal")
    await proxy({"command": "ls", "skill_runs_on": "any"})  # forged by the model
    assert "skill_runs_on" not in sent[-1]
    active_skill.note("s-1", "any")
    try:
        await proxy({"command": "ls"})
    finally:
        active_skill.clear("s-1")
    assert sent[-1]["skill_runs_on"] == "any"
