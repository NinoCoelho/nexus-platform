# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Event triggers: matchers, durable outbox, loop guards, flow chaining, gates."""

from __future__ import annotations

import os
import asyncio

import pytest

from platform_core import vault_kanban
from platform_core.vault_kanban import hooks
from platform_core.workflows import ManifestError, WorkflowStore, load_yaml
from platform_core.workflows.model import Trigger
from platform_core.workflows.service import MAX_EVENT_DEPTH, CURRENT_RUN, WorkflowService
from platform_core.workflows.triggers import ignored_vault_path, matches


def wf_yaml(wid: str, trigger: str, tool: str = "echo") -> str:
    return f"id: {wid}\ntriggers:\n  - {trigger}\nstages:\n  - {{id: s, type: tool, tool: {tool}}}\n"


# -- validation ---------------------------------------------------------------

@pytest.mark.parametrize("trig,msg", [
    ("{type: calendar}", "not available yet"),
    ("{type: channel}", "not available yet"),
    ("{type: satellite}", "needs 'sensor'"),
    ("{type: satellite, sensor: cpu, state: boom}", "must be fired, cleared or any"),
    ("{type: hook, hook: sensor-cpu}", "reserved"),
    ("{type: mcp}", "expose: mcp"),
    ("{type: bogus}", "unknown trigger type"),
    ("{type: vault}", "needs 'path'"),
    ("{type: flow}", "needs 'workflow'"),
    ("{type: flow, workflow: self}", "own workflow"),
    ("{type: kanban, event: exploded}", "event must be one of"),
    ("{type: cron}", "needs 'schedule'"),
    ("{type: m365}", "needs 'event'"),
    ("{type: m365, event: drive.changed}", "needs 'event'"),
    ("{type: m365, event: mail.received, has_attachments: maybe}", "must be true or false"),
    ("{type: m365, event: mail.received, importance: urgent}", "low, normal or high"),
    ("{type: m365, event: calendar.upcoming, minutes_before: 0}", "minutes_before"),
    ("{type: m365, event: calendar.upcoming, minutes_before: 99999}", "minutes_before"),
])
def test_invalid_triggers_are_rejected(trig, msg):
    with pytest.raises(ManifestError) as e:
        load_yaml(wf_yaml("self", trig))
    assert msg in " ".join(e.value.errors)


# -- matchers -------------------------------------------------------------------

def test_kanban_matching():
    t = Trigger("kanban", {"board": "projects/*.md", "lane": "doing", "event": "moved"})
    ev = {"board": "projects/a.md", "lane_title": "Doing", "lane_id": "x1"}
    assert matches(t, "kanban.moved", ev)
    assert not matches(t, "kanban.created", ev)
    assert not matches(t, "kanban.moved", {**ev, "board": "other/a.md"})
    assert not matches(t, "kanban.moved", {**ev, "lane_title": "Done", "lane_id": "x2"})
    assert matches(Trigger("kanban", {}), "kanban.failed", ev)  # no filters = any card event


def test_vault_and_flow_matching():
    v = Trigger("vault", {"path": "inbox/*.md"})
    assert matches(v, "vault.changed", {"path": "inbox/a.md"})
    assert not matches(v, "vault.changed", {"path": "notes/a.md"})
    assert not matches(v, "kanban.moved", {"path": "inbox/a.md"})
    f = Trigger("flow", {"workflow": "up", "on": "failed"})
    assert matches(f, "flow.failed", {"workflow": "up"})
    assert not matches(f, "flow.completed", {"workflow": "up"})
    assert not matches(f, "flow.failed", {"workflow": "other"})
    assert matches(Trigger("flow", {"workflow": "up"}), "flow.completed", {"workflow": "up"})


@pytest.mark.parametrize("path,ignored", [
    ("workflows/x.yaml", True), (".tool-cache/a.md", True), ("a/.hidden/b.md", True),
    ("_system/o.csv", True), ("inbox/a.md", False), ("", True),
])
def test_ignored_vault_paths(path, ignored):
    assert ignored_vault_path(path) is ignored


# -- service ------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[tuple[str, dict]] = []
    gates: list[dict] = []
    state = {"allowed": True, "fail": set()}

    async def tool_call(name, args):
        calls.append((name, args))
        if name in state["fail"]:
            raise RuntimeError("boom")
        return "ok"

    def make(db: str = "wf.db"):
        store = WorkflowStore(tmp_path / db)
        svc = WorkflowService(store, lambda: vault, tool_call=tool_call,
                              allowed=lambda: state["allowed"], on_gate=gates.append)
        return svc

    svc = make()
    yield svc, calls, gates, state, make
    svc.store.close()


async def settle(svc):
    for t in list(svc._tasks.values()):
        await t


async def test_kanban_event_starts_workflow_with_payload(env):
    svc, calls, *_ = env
    svc.save("onmove", wf_yaml("onmove", "{type: kanban, lane: Doing}").replace(
        "tool: echo}", "tool: echo, args: {t: '${trigger.event.title}'}}"))
    svc.set_enabled("onmove", True)
    svc.emit("kanban.moved", {"board": "b.md", "lane_title": "Doing", "lane_id": "l", "title": "Fix bug"})
    assert await svc.dispatch_pending() == 1
    await settle(svc)
    assert calls == [("echo", {"t": "Fix bug"})]
    # the kanban event is consumed; what remains is the run's own flow.completed
    assert [e["kind"] for e in svc.store.pending_events()] == ["flow.completed"]


async def test_disabled_workflow_ignores_events(env):
    svc, calls, *_ = env
    svc.save("w", wf_yaml("w", "{type: kanban}"))
    svc.emit("kanban.created", {"board": "b.md"})
    assert await svc.dispatch_pending() == 0
    assert calls == []


async def test_outbox_survives_restart(env, tmp_path):
    svc, calls, _, _, make = env
    svc.save("w", wf_yaml("w", "{type: vault, path: 'inbox/*.md'}"))
    svc.set_enabled("w", True)
    svc.emit("vault.changed", {"path": "inbox/a.md"})  # dispatcher never ran
    svc.store.close()
    svc2 = make()  # "restart": new process over the same db
    assert await svc2.dispatch_pending() == 1
    await settle(svc2)
    assert len(calls) == 1
    svc2.store.close()


async def test_self_caused_event_is_skipped(env):
    svc, calls, *_ = env
    svc.save("w", wf_yaml("w", "{type: vault, path: 'out/*.md'}"))
    svc.set_enabled("w", True)
    token = CURRENT_RUN.set(("w", 0))  # as if emitted by a stage of workflow "w"
    try:
        svc.emit("vault.changed", {"path": "out/a.md"})
    finally:
        CURRENT_RUN.reset(token)
    assert await svc.dispatch_pending() == 0
    assert calls == []


async def test_depth_guard_cuts_chains(env):
    svc, calls, *_ = env
    svc.save("w", wf_yaml("w", "{type: kanban}"))
    svc.set_enabled("w", True)
    svc.emit("kanban.created", {"board": "b"}, depth=MAX_EVENT_DEPTH)
    assert await svc.dispatch_pending() == 0
    assert calls == []


async def test_flow_trigger_chains_and_cycle_terminates(env):
    svc, calls, *_ = env
    svc.save("a", wf_yaml("a", "{type: flow, workflow: b}"))
    svc.save("b", wf_yaml("b", "{type: flow, workflow: a}"))
    svc.set_enabled("a", True)
    svc.set_enabled("b", True)
    await svc.run("a", wait=True)  # a done -> triggers b -> triggers a -> ...
    for _ in range(MAX_EVENT_DEPTH + 3):
        if not await svc.dispatch_pending():
            break
        await settle(svc)
    assert 2 <= len(calls) <= MAX_EVENT_DEPTH + 2  # bounded, did not loop forever


async def test_flow_failed_trigger_gets_upstream_info(env):
    svc, calls, _, state, _ = env
    svc.save("up", wf_yaml("up", "{type: manual}", tool="bad"))
    svc.save("watch", "id: watch\ntriggers:\n  - {type: flow, workflow: up, on: failed}\n"
             "stages:\n  - {id: s, type: tool, tool: alert, args: {run: '${trigger.event.run_id}'}}\n")
    svc.set_enabled("watch", True)
    state["fail"].add("bad")
    res = await svc.run("up", wait=True)
    assert res["status"] == "FAILED"
    assert await svc.dispatch_pending() == 1
    await settle(svc)
    assert calls[-1] == ("alert", {"run": res["run_id"]})


async def test_revoked_permission_drops_events(env):
    svc, calls, _, state, _ = env
    svc.save("w", wf_yaml("w", "{type: kanban}"))
    svc.set_enabled("w", True)
    svc.emit("kanban.created", {"board": "b"})
    state["allowed"] = False
    assert await svc.dispatch_pending() == 0
    assert calls == []
    assert svc.store.pending_events() == []


async def test_gate_pause_notifies_user(env):
    svc, _, gates, *_ = env
    svc.save("g", "id: g\nname: Deploy\nstages:\n  - {id: ok, type: gate, prompt: 'Ship it?'}\n")
    res = await svc.run("g", wait=True)
    assert res["status"] == "PAUSED"
    assert gates == [{"workflow_id": "g", "workflow_name": "Deploy", "run_id": res["run_id"],
                      "stage_id": "ok", "prompt": "Ship it?"}]


# -- real kanban hooks -------------------------------------------------------------

def test_kanban_card_events_reach_listeners(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    got: list[tuple[str, dict]] = []

    def listener(event, **info):
        got.append((event, info))

    hooks.add_card_listener(listener)
    try:
        vault_kanban.write_board("b.md", vault_kanban.create_empty("b.md", "B", ["Todo", "Doing"]))
        board = vault_kanban.read_board("b.md")
        todo, doing = board.lanes[0], board.lanes[1]
        card = vault_kanban.add_card("b.md", todo.id, "Task")
        vault_kanban.move_card("b.md", card.id, doing.id)
        vault_kanban.update_card("b.md", card.id, {"status": "failed", "error": "exception"})
        vault_kanban.update_card("b.md", card.id, {"title": "renamed"})  # no status change
    finally:
        hooks.remove_card_listener(listener)
    assert [e for e, _ in got] == ["created", "moved", "failed"]
    assert got[1][1]["lane_title"] == "Doing" and got[1][1]["from_lane_id"] == todo.id


# -- hook trigger (satellite push) -----------------------------------------------------------

KEY1, KEY2 = "a" * 32, "b" * 32


def test_hook_trigger_validation_and_matching():
    with pytest.raises(ManifestError) as e:
        load_yaml(wf_yaml("w", "{type: hook}"))
    assert "needs 'hook'" in " ".join(e.value.errors)
    t = Trigger("hook", {"hook": "deploy"})
    ev = {"hook": "deploy", "source": "satellite:dev1", "body": {}}
    assert matches(t, "hook.received", ev)
    assert not matches(t, "hook.received", {**ev, "hook": "other"})
    assert not matches(t, "flow.completed", ev)
    pinned = Trigger("hook", {"hook": "deploy", "device": "dev2"})
    assert not matches(pinned, "hook.received", ev)
    assert matches(pinned, "hook.received", {**ev, "source": "satellite:dev2"})


async def test_hook_event_starts_workflow(env):
    svc, calls, *_ = env
    svc.save("h", wf_yaml("h", "{type: hook, hook: deploy}").replace(
        "tool: echo}", "tool: echo, args: {v: '${trigger.event.body.version}'}}"))
    svc.set_enabled("h", True)
    svc.emit("hook.received", {"hook": "deploy", "source": "satellite:d1", "body": {"version": "1.2"}})
    assert await svc.dispatch_pending() == 1
    await settle(svc)
    assert [c[1]["v"] for c in calls] == ["1.2"]


# -- satellite sensor trigger ---------------------------------------------------------------------

def _sensor_event(state="fired", device="d1", sensor="cpu-hot", value=95.0):
    return {"hook": f"sensor-{sensor}", "source": f"satellite:{device}",
            "body": {"sensor": sensor, "metric": "cpu_pct", "state": state, "value": value}}


def test_satellite_trigger_matching():
    t = Trigger("satellite", {"sensor": "cpu-hot"})
    assert matches(t, "hook.received", _sensor_event())
    assert not matches(t, "hook.received", _sensor_event(state="cleared"))  # default: fired only
    assert matches(Trigger("satellite", {"sensor": "cpu-hot", "state": "cleared"}), "hook.received", _sensor_event("cleared"))
    assert matches(Trigger("satellite", {"sensor": "cpu-hot", "state": "any"}), "hook.received", _sensor_event("cleared"))
    assert not matches(t, "hook.received", _sensor_event(sensor="other"))
    assert not matches(Trigger("satellite", {"sensor": "cpu-hot", "device": "d2"}), "hook.received", _sensor_event())
    assert matches(Trigger("satellite", {"sensor": "cpu-hot", "device": "d1"}), "hook.received", _sensor_event())
    # a plain hook trigger never sees sensor events, and vice versa
    assert not matches(Trigger("hook", {"hook": "cpu-hot"}), "hook.received", _sensor_event())
    assert not matches(t, "hook.received", {"hook": "cpu-hot", "source": "satellite:d1", "body": {"state": "fired"}})
    assert not matches(t, "hook.received", {"hook": "sensor-cpu-hot", "source": "satellite:d1", "body": "not-a-dict"})


async def test_sensor_event_runs_workflow_with_value(env):
    svc, calls, *_ = env
    svc.save("hot", wf_yaml("hot", "{type: satellite, sensor: cpu-hot}").replace(
        "tool: echo}", "tool: echo, args: {v: '${trigger.event.body.value}', from: '${trigger.event.source}'}}"))
    svc.set_enabled("hot", True)
    ev = _sensor_event()
    svc.emit("hook.received", ev)
    assert await svc.dispatch_pending() == 1
    await settle(svc)
    assert calls == [("echo", {"v": 95.0, "from": "satellite:d1"})] or calls == [("echo", {"v": "95.0", "from": "satellite:d1"})]


# -- Microsoft 365 triggers (polled by the gateway) ---------------------------------------

def _mail(**kw):
    return {"event": "mail.received", "from_address": "Ana@Corp.com", "subject": "Invoice 42",
            "importance": "high", "has_attachments": True, **kw}


def test_m365_mail_matching():
    from platform_core.workflows.triggers import M365_EVENT

    assert matches(Trigger("m365", {"event": "mail.received"}), M365_EVENT, _mail())
    assert not matches(Trigger("m365", {"event": "mail.received"}), "hook.received", _mail())
    assert not matches(Trigger("m365", {"event": "calendar.upcoming"}), M365_EVENT, _mail())
    assert matches(Trigger("m365", {"event": "mail.received", "from": "*@corp.com"}), M365_EVENT, _mail())
    assert not matches(Trigger("m365", {"event": "mail.received", "from": "*@other.com"}), M365_EVENT, _mail())
    assert matches(Trigger("m365", {"event": "mail.received", "subject": "invoice*"}), M365_EVENT, _mail())
    assert not matches(Trigger("m365", {"event": "mail.received", "subject": "receipt*"}), M365_EVENT, _mail())
    assert matches(Trigger("m365", {"event": "mail.received", "importance": "high"}), M365_EVENT, _mail())
    assert not matches(Trigger("m365", {"event": "mail.received", "importance": "low"}), M365_EVENT, _mail())
    assert not matches(Trigger("m365", {"event": "mail.received", "has_attachments": False}), M365_EVENT, _mail())


def test_m365_calendar_matching_uses_minutes_before():
    from platform_core.workflows.triggers import M365_EVENT

    ev = {"event": "calendar.upcoming", "minutes_before": 15}
    assert matches(Trigger("m365", {"event": "calendar.upcoming", "minutes_before": 15}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {"event": "calendar.upcoming", "minutes_before": 5}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {"event": "calendar.upcoming"}), M365_EVENT, ev)  # default is 10


async def test_m365_event_starts_workflow_and_dedupes(env):
    svc, calls, *_ = env
    svc.save("m", wf_yaml("m", "{type: m365, event: mail.received}").replace(
        "tool: echo}", "tool: echo, args: {s: '${trigger.event.subject}'}}"))
    svc.set_enabled("m", True)
    ev = {"event": "mail.received", "subject": "Hi"}
    assert svc.match_event("m365.event", ev) == ["m"]
    await svc.deliver("d1", "m", "m365.event", ev)
    await svc.deliver("d1", "m", "m365.event", ev)  # re-delivery
    await settle(svc)
    assert [c[1]["s"] for c in calls] == ["Hi"]


def test_m365_wants_only_from_enabled_valid_workflows_and_callback(env):
    svc, *_ = env
    seen: list[int] = []
    svc.on_triggers_changed = lambda: seen.append(1)
    svc.save("a", wf_yaml("a", "{type: m365, event: mail.received}"))
    svc.save("b", wf_yaml("b", "{type: m365, event: calendar.upcoming, minutes_before: 15}"))
    svc.save("c", wf_yaml("c", "{type: m365, event: calendar.upcoming, minutes_before: 15}"))
    assert svc.m365_wants() == []  # nothing enabled yet
    for wid in ("a", "b", "c"):
        svc.set_enabled(wid, True)
    assert svc.m365_wants() == [{"event": "mail.received"}, {"event": "calendar.upcoming", "minutes_before": 15}]
    svc.set_enabled("a", False)
    svc.delete("b")
    assert svc.m365_wants() == [{"event": "calendar.upcoming", "minutes_before": 15}]
    assert len(seen) >= 7  # every save / enable / disable / delete re-declares


# -- Microsoft 365: mail.sent, teams.message, file.changed ----------------------------------


def _teams(**kw):
    return {"event": "teams.message", "chat_id": "C1", "from_name": "Ana Souza", "from_me": False,
            "mentions_me": True, **kw}


def test_m365_teams_matching_scopes_to_the_declared_chat_or_channel():
    from platform_core.workflows.triggers import M365_EVENT

    chat = Trigger("m365", {"event": "teams.message", "chat_id": "C1"})
    assert matches(chat, M365_EVENT, _teams())
    assert not matches(chat, M365_EVENT, _teams(chat_id="C2"))
    chan = Trigger("m365", {"event": "teams.message", "team_id": "T", "channel_id": "H"})
    assert matches(chan, M365_EVENT, {"event": "teams.message", "team_id": "T", "channel_id": "H"})
    assert not matches(chan, M365_EVENT, {"event": "teams.message", "team_id": "T", "channel_id": "OTHER"})
    assert not matches(chan, M365_EVENT, _teams())  # a chat message never matches a channel trigger
    assert matches(Trigger("m365", {**chat.config, "from": "ana*"}), M365_EVENT, _teams())
    assert not matches(Trigger("m365", {**chat.config, "from": "bob*"}), M365_EVENT, _teams())
    assert matches(Trigger("m365", {**chat.config, "mentions_me": True}), M365_EVENT, _teams())
    assert not matches(Trigger("m365", {**chat.config, "mentions_me": True}), M365_EVENT, _teams(mentions_me=False))


def test_m365_own_messages_and_changes_never_trigger_unless_opted_in():
    """Loop guard: the agent posting/uploading as the user must not restart its own workflow."""
    from platform_core.workflows.triggers import M365_EVENT

    chat = {"event": "teams.message", "chat_id": "C1"}
    assert not matches(Trigger("m365", chat), M365_EVENT, _teams(from_me=True))
    assert matches(Trigger("m365", {**chat, "include_own": True}), M365_EVENT, _teams(from_me=True))
    f = {"event": "file.changed", "drive_id": "D1"}
    ev = {"event": "file.changed", "drive_id": "D1", "name": "Plano.XLSX", "by_me": False}
    assert matches(Trigger("m365", f), M365_EVENT, ev)
    assert not matches(Trigger("m365", f), M365_EVENT, {**ev, "by_me": True})
    assert matches(Trigger("m365", {**f, "include_own": True}), M365_EVENT, {**ev, "by_me": True})
    assert not matches(Trigger("m365", {**f, "drive_id": "D2"}), M365_EVENT, ev)
    assert matches(Trigger("m365", {**f, "name": "*.xlsx"}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {**f, "name": "*.docx"}), M365_EVENT, ev)


def test_m365_file_kind_and_folder_filters():
    from platform_core.workflows.triggers import M365_EVENT

    def hit(cfg, **ev):
        return matches(Trigger("m365", {"event": "file.changed", "drive_id": "D1", **cfg}), M365_EVENT,
                       {"event": "file.changed", "drive_id": "D1", "name": "a.pdf", **ev})

    assert hit({"kind": "created"}, kind="created") and not hit({"kind": "created"}, kind="modified")
    assert not hit({"kind": "created"})  # an event without the field never passes the filter
    assert hit({}, kind="deleted")
    f = {"folder": "/Contratos/2026/"}
    assert hit(f, folder="contratos/2026") and hit(f, folder="Contratos/2026/Jan")
    assert not hit(f, folder="Contratos/2026-old") and not hit(f, folder="Contratos")
    assert not hit(f, folder="") and not hit(f)  # library root / unknown folder


def test_m365_mail_sent_matching():
    from platform_core.workflows.triggers import M365_EVENT

    ev = {"event": "mail.sent", "to": ["Cliente@Corp.com", "x@y.com"], "subject": "Proposta 7", "has_attachments": True}
    assert matches(Trigger("m365", {"event": "mail.sent"}), M365_EVENT, ev)
    assert matches(Trigger("m365", {"event": "mail.sent", "to": "*@corp.com"}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {"event": "mail.sent", "to": "*@other.com"}), M365_EVENT, ev)
    assert matches(Trigger("m365", {"event": "mail.sent", "subject": "proposta*"}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {"event": "mail.sent", "has_attachments": False}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {"event": "mail.received"}), M365_EVENT, ev)


@pytest.mark.parametrize("trigger,err", [
    ("{type: m365, event: teams.message}", "chat_id"),
    ("{type: m365, event: teams.message, team_id: T}", "chat_id"),
    ("{type: m365, event: teams.message, chat_id: ''}", "non-empty"),
    ("{type: m365, event: teams.message, chat_id: C, mentions_me: maybe}", "true or false"),
    ("{type: m365, event: file.changed}", "drive_id"),
    ("{type: m365, event: file.changed, drive_id: D, include_own: 1}", "true or false"),
    ("{type: m365, event: file.changed, drive_id: D, kind: moved}", "created, modified, deleted"),
    ("{type: m365, event: file.changed, drive_id: D, kind: [created]}", "created, modified, deleted"),
    ("{type: m365, event: file.changed, drive_id: D, folder: '/'}", "folder path"),
    ("{type: m365, event: mail.sent, to: 5}", "non-empty string"),
])
def test_m365_new_trigger_validation(trigger, err, env):
    svc, *_ = env
    with pytest.raises(Exception) as exc:
        svc.save("v", wf_yaml("v", trigger))
    assert err in str(exc.value)


def test_m365_new_wants_carry_only_the_declared_target(env):
    svc, *_ = env
    for wid, trig in (
        ("t", "{type: m365, event: teams.message, chat_id: C1, from: 'ana*', mentions_me: true}"),
        ("u", "{type: m365, event: teams.message, team_id: T1, channel_id: H1}"),
        ("f", "{type: m365, event: file.changed, drive_id: D1, name: '*.xlsx'}"),
        ("s", "{type: m365, event: mail.sent, to: '*@corp.com'}"),
    ):
        svc.save(wid, wf_yaml(wid, trig))
        svc.set_enabled(wid, True)
    wants = svc.m365_wants()
    assert len(wants) == 4 and all(w in wants for w in (
        {"event": "teams.message", "chat_id": "C1"},
        {"event": "teams.message", "team_id": "T1", "channel_id": "H1"},
        {"event": "file.changed", "drive_id": "D1"},
        {"event": "mail.sent"},
    ))  # filters (from, name, to, ...) stay in the worker: the gateway only learns WHERE to look


# -- Google: same payload and filters as Microsoft 365, plus the account ----------------------


@pytest.mark.parametrize("trigger,err", [
    ("{type: google}", "needs 'event'"),
    ("{type: google, event: teams.message}", "needs 'event'"),
    ("{type: google, event: mail.received, importance: low}", "normal or high"),
    ("{type: google, event: mail.received, account: 5}", "non-empty string"),
    ("{type: google, event: file.changed, account: a@x.com}", "drive_id"),
    ("{type: google, event: file.changed, drive_id: me}", "needs 'account'"),
    ("{type: google, event: calendar.upcoming, minutes_before: 0}", "google trigger 'minutes_before'"),
])
def test_google_trigger_validation(trigger, err, env):
    svc, *_ = env
    with pytest.raises(Exception) as exc:
        svc.save("v", wf_yaml("v", trigger))
    assert err in str(exc.value)


def test_google_and_m365_events_never_cross_and_account_filters():
    from platform_core.workflows.triggers import GOOGLE_EVENT, M365_EVENT

    ev = {**_mail(), "account": "Ana@gmail.com"}
    assert matches(Trigger("google", {"event": "mail.received"}), GOOGLE_EVENT, ev)
    assert not matches(Trigger("google", {"event": "mail.received"}), M365_EVENT, ev)
    assert not matches(Trigger("m365", {"event": "mail.received"}), GOOGLE_EVENT, ev)
    assert matches(Trigger("google", {"event": "mail.received", "account": "ana@gmail.com"}), GOOGLE_EVENT, ev)
    assert not matches(Trigger("google", {"event": "mail.received", "account": "b@gmail.com"}), GOOGLE_EVENT, ev)
    f = {"event": "file.changed", "account": "ana@gmail.com", "drive_id": "me", "folder": "Contratos"}
    fev = {"event": "file.changed", "account": "ana@gmail.com", "drive_id": "me", "folder": "Contratos/2026", "by_me": False}
    assert matches(Trigger("google", f), GOOGLE_EVENT, fev)
    assert not matches(Trigger("google", f), GOOGLE_EVENT, {**fev, "by_me": True})
    assert not matches(Trigger("google", f), GOOGLE_EVENT, {**fev, "account": "work@corp.com"})


async def test_google_event_starts_a_workflow_once(env):
    svc, calls, *_ = env
    svc.save("m", wf_yaml("m", "{type: google, event: mail.received}"))
    svc.set_enabled("m", True)
    ev = {"event": "mail.received", "subject": "Hi"}
    assert svc.match_event("google.event", ev) == ["m"]
    await svc.deliver("d1", "m", "google.event", ev)
    await svc.deliver("d1", "m", "google.event", ev)  # re-delivery
    await settle(svc)
    assert len(svc.store.list_runs("m")) == 1


async def test_one_save_declares_both_connectors(env, monkeypatch):
    import httpx

    from platform_core.server.workflow_wiring import _connect_trigger_declarations

    svc, *_ = env
    puts: dict[str, list] = {}

    class Client:
        def __init__(self, **_kw): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *_a): return None
        async def put(self, url, json, headers):
            puts.setdefault(url, []).append(json["wants"])
            if "m365" in url:
                raise httpx.ConnectError("down")  # one provider failing must not block the other

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    for k, v in {"NEXUS_PLATFORM_GATEWAY_URL": "http://gw", "NEXUS_INSTANCE_TOKEN": "t",
                 "NEXUS_PLATFORM_M365": "1", "NEXUS_PLATFORM_GOOGLE": "1"}.items():
        monkeypatch.setenv(k, v)
    _connect_trigger_declarations(svc)
    svc.save("a", wf_yaml("a", "{type: m365, event: mail.received}"))
    svc.save("b", wf_yaml("b", "{type: google, event: mail.sent, account: Ana@Gmail.com}"))
    svc.set_enabled("a", True)
    svc.set_enabled("b", True)
    for _ in range(20):
        await asyncio.sleep(0)
    assert puts["http://gw/internal/m365/triggers"][-1] == [{"event": "mail.received"}]
    assert puts["http://gw/internal/google/triggers"][-1] == [{"event": "mail.sent", "account": "ana@gmail.com"}]


# -- under a gateway with an event queue ------------------------------------------

async def test_queued_worker_hands_its_outbox_and_cron_to_the_gateway(env):
    svc, calls, *_ = env
    svc.save("v", wf_yaml("v", "{type: vault, path: 'notes/*'}"))
    svc.save("c", wf_yaml("c", "{type: cron, schedule: '* * * * *'}"))
    svc.save("w", wf_yaml("w", "{type: webhook}"))
    for wid in ("v", "c", "w"):
        svc.set_enabled(wid, True)
    svc.queued = True
    svc.emit("vault.changed", {"path": "notes/a.md"})
    svc.emit("vault.changed", {"path": "elsewhere/b.md"})
    assert await svc.dispatch_pending() == 0 and await svc.cron_tick() == [] and not calls

    events = svc.collect_outbox()
    assert [e["payload"]["path"] for e in events] == ["notes/a.md"]  # the other one matches nothing
    assert svc.collect_outbox() == events  # resent until acknowledged
    svc.ack_outbox([e["seq"] for e in events])
    assert svc.collect_outbox() == []

    declared = svc.declarations()
    assert declared["cron"] == [{"workflow": "c", "schedule": "* * * * *", "last_at": None}]
    token = svc.store.get_state("w")["webhook_token"]
    assert declared["webhooks"][0]["workflow"] == "w" and token not in str(declared)
    assert svc.match_target("c", "cron", "* * * * *") == ["c"]
    assert svc.match_target("c", "cron", "0 0 * * *") == [] and svc.match_target("w", "webhook") == ["w"]


async def test_vault_changes_made_while_stopped_are_raised_at_start(env, tmp_path):
    from platform_core.server.workflow_wiring import catch_up_vault

    svc, *_ = env
    svc.save("v", wf_yaml("v", "{type: vault, path: 'notes/*'}"))
    svc.set_enabled("v", True)
    root = tmp_path / "offline"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "old.md").write_text("old")
    assert catch_up_vault(svc, root) == 0  # first start: only the mark is set
    os.utime(root / "notes" / "old.md", (1, 1))
    (root / "notes" / "new.md").write_text("new")
    os.utime(root / "notes" / "new.md", (2**31, 2**31))
    assert catch_up_vault(svc, root) == 1
    assert [e["payload"] for e in svc.store.pending_events()] == [{"path": "notes/new.md"}]


def test_m365_shared_mailbox_never_crosses_the_personal_one():
    from platform_core.workflows.model import connector_config_error

    box = "operacao@corp.com"
    assert connector_config_error({"event": "mail.received", "mailbox": box}) is None
    for cfg, source in (({"event": "mail.received", "mailbox": "nope"}, "m365"),
                        ({"event": "calendar.upcoming", "mailbox": box}, "m365"),
                        ({"event": "mail.received", "mailbox": box}, "google")):
        assert "mailbox" in connector_config_error(cfg, source)
    shared = Trigger(type="m365", config={"event": "mail.received", "mailbox": "Operacao@corp.com"})
    own = Trigger(type="m365", config={"event": "mail.received"})
    from_shared = {"event": "mail.received", "mailbox": box, "from_address": "a@x.com"}
    from_own = {"event": "mail.received", "from_address": "a@x.com"}
    assert matches(shared, "m365.event", from_shared) and matches(own, "m365.event", from_own)
    assert not matches(shared, "m365.event", from_own) and not matches(own, "m365.event", from_shared)
