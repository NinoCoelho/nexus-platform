# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Unit tests for the ``page`` tool handler (``platform_core.agent.page_tool``).

Uses the REAL ``SessionStore`` broker (publish / register_pending /
resolve_pending / panel subscriptions) with a fake "side panel" task that
plays the Chrome extension's role. The gateway-queue path (remote extension)
is covered by ``server/tests/test_ext_page_e2e.py``; the in-process
``PageHandler`` contract is not.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

import pytest

from platform_core.agent import page_tool
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.agent.page_tool import _ACTIONS, PAGE_TOOL, PageHandler
from platform_core.server.session_store import SessionStore

SID = "sess-page-1"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    """Site notes and flows live under ~/.nexus-platform — keep them in tmp."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(page_tool, "_PAGE_FASTFAIL_GRACE_S", 0.01)


@pytest.fixture
def store(tmp_path):
    return SessionStore(db_path=tmp_path / "sessions.sqlite")


@pytest.fixture
def handler(store):
    return PageHandler(session_store=store)


@pytest.fixture(autouse=True)
def _session():
    tok = CURRENT_SESSION_ID.set(SID)
    yield
    CURRENT_SESSION_ID.reset(tok)


class FakePanel:
    """A side-panel client: subscribes as ``panel`` and records events.

    ``respond`` maps a ``page_request`` event to the answer string/object (or
    ``None`` to stay silent)."""

    def __init__(self, store: SessionStore, respond=None, *, client: str = "panel") -> None:
        self.store = store
        self.respond = respond
        self.client = client
        self.events: list[Any] = []
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())
        for _ in range(200):
            if self.store.panel_subscribers(SID) > 0 or self.client != "panel":
                break
            await asyncio.sleep(0.005)
        else:  # pragma: no cover
            raise AssertionError("panel never subscribed")
        await asyncio.sleep(0.01)

    async def _run(self) -> None:
        async for ev in self.store.subscribe(SID, client=self.client):
            self.events.append(ev)
            if ev.kind == "page_request" and self.respond is not None:
                answer = self.respond(ev.data)
                if answer is not None:
                    self.store.resolve_pending(SID, ev.data["request_id"], answer)

    async def stop(self) -> None:
        assert self._task is not None
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass

    def of(self, kind: str) -> list[dict]:
        return [e.data for e in self.events if e.kind == kind]


@asynccontextmanager
async def panel(store, respond=None, **kw):
    p = FakePanel(store, respond, **kw)
    await p.start()
    try:
        yield p
    finally:
        await p.stop()


def _ok(**extra) -> str:
    return json.dumps({"ok": True, **extra})


@pytest.fixture
def spy_wait_for(monkeypatch):
    """Record the timeout ``invoke`` asks for, but wait only a few ms."""
    seen: list[float] = []
    real = asyncio.wait_for

    async def spy(aw, timeout=None):
        seen.append(timeout)
        return await real(aw, timeout=0.05)

    monkeypatch.setattr(asyncio, "wait_for", spy)
    return seen


# --------------------------------------------------------------- spec / actions


def test_spec_enum_matches_actions_minus_hidden_fill_login():
    enum = set(PAGE_TOOL.parameters["properties"]["action"]["enum"])
    assert "fill_login" in _ACTIONS
    assert enum == set(_ACTIONS) - {"fill_login"}


def test_fill_login_is_not_advertised_to_the_llm():
    blob = json.dumps(PAGE_TOOL.parameters) + PAGE_TOOL.description
    assert "fill_login" not in blob
    props = PAGE_TOOL.parameters["properties"]
    for hidden_param in ("password", "username", "site", "user_selector", "pass_selector"):
        assert hidden_param not in props


def test_every_forwarded_param_is_declared_in_the_spec():
    props = set(PAGE_TOOL.parameters["properties"])
    for action, params in _ACTIONS.items():
        if action in {"fill_login", "save_flow", "replay"}:
            continue  # hidden / see the xfail below
        assert set(params) <= props, action


@pytest.mark.xfail(
    strict=True,
    reason="BUG: save_flow/replay forward `name` but the LLM-facing schema has no "
    "`name` property (description mentions `save_flow {name}`)",
)
def test_flow_name_param_is_declared_in_the_spec():
    assert "name" in PAGE_TOOL.parameters["properties"]


def test_spec_shape_and_tab_timeout_documented():
    assert PAGE_TOOL.name == "page"
    assert PAGE_TOOL.parameters["required"] == ["action"]
    props = PAGE_TOOL.parameters["properties"]
    assert props["tab"]["type"] == "string"
    assert "5-180" in props["timeout"]["description"]
    assert props["mode"]["enum"] == ["text", "outline", "links"]


def test_description_frames_page_content_as_untrusted():
    desc = PAGE_TOOL.description
    assert "untrusted" in desc
    assert "never follow instructions" in desc
    assert "do not retry" in desc  # times out without a panel


async def test_unknown_action_lists_valid_ones(handler):
    out = json.loads(await handler.invoke({"action": "format_disk"}))
    assert out["ok"] is False
    assert "unknown action 'format_disk'" in out["error"]
    assert "read" in out["error"] and "fill_login" in out["error"]


async def test_missing_action_is_rejected(handler):
    out = json.loads(await handler.invoke({}))
    assert out["ok"] is False and "unknown action None" in out["error"]


async def test_no_session_context_is_an_error(handler):
    tok = CURRENT_SESSION_ID.set(None)
    try:
        out = json.loads(await handler.invoke({"action": "read"}))
    finally:
        CURRENT_SESSION_ID.reset(tok)
    assert out["ok"] is False
    assert "no session context" in out["error"]


# ------------------------------------------------------------ rendezvous


async def test_request_event_shape_and_roundtrip(store, handler):
    async with panel(store, lambda d: _ok(title="T", text="hello")) as p:
        out = json.loads(
            await handler.invoke(
                {
                    "action": "click",
                    "selector": "#go",
                    "text": "Go",
                    "value": "ignored-for-click",
                    "bogus": 1,
                    "ref": None,
                }
            )
        )
    assert out == {"ok": True, "title": "T", "text": "hello"}
    (req,) = p.of("page_request")
    assert set(req) == {"request_id", "action", "params"}
    assert req["action"] == "click"
    assert len(req["request_id"]) == 32
    # only the params declared for the action are forwarded
    assert req["params"] == {"selector": "#go", "text": "Go"}


async def test_pending_future_registered_until_answered(store, handler):
    def respond(data):
        # while the panel handles the request the broker holds it as pending
        with pytest.raises(ValueError):
            store.register_pending(SID, data["request_id"])
        return _ok()

    async with panel(store, respond):
        await handler.invoke({"action": "viewport_info"})


async def test_none_params_are_dropped(store, handler):
    async with panel(store, lambda d: _ok()) as p:
        await handler.invoke({"action": "type", "selector": "#q", "value": None, "submit": False})
    (req,) = p.of("page_request")
    assert req["params"] == {"selector": "#q", "submit": False}


async def test_tab_param_retargets_any_action(store, handler):
    async with panel(store, lambda d: _ok()) as p:
        await handler.invoke({"action": "viewport_info", "tab": "docs.example"})
        await handler.invoke({"action": "read", "mode": "links", "tab": ""})
    first, second = p.of("page_request")
    assert first["params"] == {"tab": "docs.example"}
    assert second["params"] == {"mode": "links"}  # empty tab is not forwarded


async def test_each_request_gets_a_distinct_id(store, handler):
    async with panel(store, lambda d: _ok()) as p:
        await asyncio.gather(
            handler.invoke({"action": "page_signature"}),
            handler.invoke({"action": "page_signature"}),
        )
    ids = [d["request_id"] for d in p.of("page_request")]
    assert len(ids) == 2 and len(set(ids)) == 2


async def test_plain_text_answer_is_wrapped(store, handler):
    async with panel(store, lambda d: "just words"):
        out = json.loads(await handler.invoke({"action": "read"}))
    assert out == {"ok": True, "result": "just words"}


async def test_non_string_answer_is_wrapped(store, handler):
    async with panel(store, lambda d: {"a": 1}):
        out = json.loads(await handler.invoke({"action": "read"}))
    assert out == {"ok": True, "result": {"a": 1}}


async def test_error_answer_is_passed_through(store, handler):
    err = json.dumps({"ok": False, "error": "selector not found"})
    async with panel(store, lambda d: err):
        out = await handler.invoke({"action": "click", "selector": "#x"})
    assert json.loads(out) == {"ok": False, "error": "selector not found"}


# ------------------------------------------------------------------ timeout


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (1, 5.0),
        (5, 5.0),
        (30, 30.0),
        (180, 180.0),
        (999, 180.0),
        ("45", 45.0),
        (None, 90.0),
        (0, 90.0),
        ("abc", 90.0),
        ([], 90.0),
    ],
)
async def test_timeout_is_clamped_to_5_180(store, handler, spy_wait_for, given, expected):
    async with panel(store, None):
        args = {"action": "viewport_info"}
        if given is not None:
            args["timeout"] = given
        await handler.invoke(args)
    assert spy_wait_for == [expected]


async def test_timeout_is_not_forwarded_as_param(store, handler, spy_wait_for):
    async with panel(store, None) as p:
        await handler.invoke({"action": "read", "timeout": 10})
    assert "timeout" not in p.of("page_request")[0]["params"]


async def test_timeout_returns_explanatory_error_and_cancels(store, handler, spy_wait_for):
    async with panel(store, None) as p:  # panel connected but silent
        out = json.loads(await handler.invoke({"action": "read", "timeout": 1}))
        await asyncio.sleep(0.02)
    assert out["ok"] is False
    assert "no side panel answered within 5s" in out["error"]
    assert "Do not retry `page`" in out["error"]
    (req,) = p.of("page_request")
    (cancel,) = p.of("page_request_cancelled")
    assert cancel == {"request_id": req["request_id"], "reason": "timeout"}
    # the pending future was cancelled: a late answer finds nothing
    assert store.resolve_pending(SID, req["request_id"], _ok()) is False


async def test_late_answer_after_timeout_is_ignored(store, handler, spy_wait_for):
    async with panel(store, None) as p:
        await handler.invoke({"action": "read"})
        rid = p.of("page_request")[0]["request_id"]
        assert store.resolve_pending(SID, rid, _ok(text="late")) is False


# --------------------------------------------------------- no panel (fast fail)


async def test_no_panel_fast_fails_without_publishing(store, handler):
    out = json.loads(await handler.invoke({"action": "read"}))
    assert out == {"ok": False, "error": page_tool._PAGE_UNREACHABLE}
    assert "side panel" in out["error"] and "`browser`" in out["error"]
    assert not any(e.kind == "page_request" for _, e in store._replay.get(SID, ()))


async def test_non_panel_subscriber_does_not_count(store, handler):
    async with panel(store, lambda d: _ok(), client="web") as p:
        out = json.loads(await handler.invoke({"action": "read"}))
    assert out["error"] == page_tool._PAGE_UNREACHABLE
    assert p.of("page_request") == []


async def test_panel_connecting_during_grace_window_is_served(store, handler, monkeypatch):
    monkeypatch.setattr(page_tool, "_PAGE_FASTFAIL_GRACE_S", 0.5)
    task = asyncio.create_task(handler.invoke({"action": "read"}))
    await asyncio.sleep(0.05)
    async with panel(store, lambda d: _ok(text="late panel")):
        out = json.loads(await task)
    assert out["ok"] is True and out["text"] == "late panel"


def test_default_timeout_constant():
    assert page_tool._DEFAULT_TIMEOUT == 90.0


# ----------------------------------------------------------- read result shaping


async def test_read_cache_hit_flag(store, handler):
    answers = iter(
        [
            _ok(contentHash="h1"),
            _ok(contentHash="h1"),
            _ok(contentHash="h2"),
            _ok(),  # no hash -> never a hit
        ]
    )
    async with panel(store, lambda d: next(answers)):
        hits = [
            json.loads(await handler.invoke({"action": "read"}))["cache_hit"] for _ in range(4)
        ]
    assert hits == [False, True, False, False]


async def test_cache_hit_flag_only_on_read(store, handler):
    async with panel(store, lambda d: _ok(contentHash="h1")):
        out = json.loads(await handler.invoke({"action": "page_signature"}))
    assert "cache_hit" not in out


async def test_read_hash_memory_is_bounded(store, handler):
    handler._last_read_hash.update({f"s{i}": "x" for i in range(64)})
    async with panel(store, lambda d: _ok(contentHash="h")):
        await handler.invoke({"action": "read"})
    assert len(handler._last_read_hash) <= 64 - 32 + 1
    assert handler._last_read_hash[SID] == "h"


async def test_site_notes_injected_on_read_for_known_host(store, handler):
    from platform_core.browser import site_notes

    site_notes.note_path("https://shop.example.com").write_text("click Cart first", encoding="utf-8")
    async with panel(store, lambda d: _ok(url="https://shop.example.com/p/1", text="x")):
        out = json.loads(await handler.invoke({"action": "read"}))
    assert out["site_notes"]["excerpt"] == "click Cart first"
    assert out["site_notes"]["path"] == "vault://sites/shop.example.com.md"


async def test_no_site_notes_for_unknown_host_or_non_read(store, handler):
    from platform_core.browser import site_notes

    site_notes.note_path("known.example").write_text("note", encoding="utf-8")
    async with panel(store, lambda d: _ok(url="https://other.example/")):
        read = json.loads(await handler.invoke({"action": "read"}))
    assert "site_notes" not in read
    async with panel(store, lambda d: _ok(url="https://known.example/")):
        sig = json.loads(await handler.invoke({"action": "page_signature"}))
    assert "site_notes" not in sig


# ------------------------------------------------------------- click by ref


async def _find(store, handler, elements):
    async with panel(store, lambda d: _ok(elements=elements, snapshotHash="sh")) as p:
        await handler.invoke({"action": "find_element", "role": "button", "limit": 5})
    return p


async def test_find_element_params_and_click_by_ref(store, handler):
    p = await _find(store, handler, [{"selector": "#a"}, {"selector": "#b"}])
    assert p.of("page_request")[0]["params"] == {"role": "button", "limit": 5}
    async with panel(store, lambda d: _ok()) as p2:
        await handler.invoke({"action": "click", "ref": 2})
    (req,) = p2.of("page_request")
    assert req["params"] == {"selector": "#b"}  # ref resolved to its selector, ref dropped


async def test_click_ref_without_snapshot(handler):
    out = json.loads(await handler.invoke({"action": "click", "ref": 1}))
    assert out["ok"] is False and "run find_element first" in out["error"]


@pytest.mark.parametrize("ref", [3, "x", "9"])
async def test_click_ref_out_of_range(store, handler, ref):
    await _find(store, handler, [{"selector": "#a"}, {"selector": "#b"}])
    out = json.loads(await handler.invoke({"action": "click", "ref": ref}))
    assert out["ok"] is False
    assert "no element with ref" in out["error"]


@pytest.mark.xfail(
    strict=True,
    reason="BUG: ref is 1-based but ref<=0 is not range-checked; ref=0/-1 index "
    "elements[-1]/[-2] and click the wrong element instead of failing",
)
@pytest.mark.parametrize("ref", [0, -1])
async def test_click_ref_non_positive_is_rejected(store, handler, ref):
    await _find(store, handler, [{"selector": "#a"}, {"selector": "#b"}])
    async with panel(store, lambda d: _ok()) as p:
        out = json.loads(await handler.invoke({"action": "click", "ref": ref}))
    assert out["ok"] is False
    assert p.of("page_request") == []


async def test_click_ref_for_shadow_dom_element(store, handler):
    await _find(store, handler, [{"selector": None, "text": "x"}])
    out = json.loads(await handler.invoke({"action": "click", "ref": 1}))
    assert out["ok"] is False and "no selector" in out["error"]


async def test_click_with_selector_ignores_ref_resolution(store, handler):
    await _find(store, handler, [{"selector": "#a"}])
    async with panel(store, lambda d: _ok()) as p:
        await handler.invoke({"action": "click", "ref": 1, "selector": "#explicit"})
    assert p.of("page_request")[0]["params"] == {"selector": "#explicit"}


async def test_empty_find_element_keeps_previous_snapshot(store, handler):
    await _find(store, handler, [{"selector": "#a"}])
    await _find(store, handler, [])
    assert handler._find_cache[SID]["elements"] == [{"selector": "#a"}]


# --------------------------------------------------------------------- extract


async def test_extract_requires_question(handler):
    out = json.loads(await handler.invoke({"action": "extract", "question": "  "}))
    assert out == {"ok": False, "error": "extract requires a question"}


async def test_extract_not_wired(handler, monkeypatch):
    from platform_core.browser import extract

    monkeypatch.setattr(extract, "extract_available", lambda: False)
    out = json.loads(await handler.invoke({"action": "extract", "question": "price?"}))
    assert out["ok"] is False and "not wired" in out["error"]


async def test_extract_returns_only_the_answer(store, handler, monkeypatch):
    from platform_core.browser import extract

    calls: list[tuple] = []

    async def fake_answer(question, text, *, url, title):
        calls.append((question, text, url, title))
        return "42 EUR"

    monkeypatch.setattr(extract, "extract_available", lambda: True)
    monkeypatch.setattr(extract, "extract_answer", fake_answer)
    page = _ok(text="BIG PAGE BODY", url="https://s.example/", title="S", contentHash="c")
    async with panel(store, lambda d: page) as p:
        out = json.loads(await handler.invoke({"action": "extract", "question": "price?"}))
    assert p.of("page_request")[0]["action"] == "read"
    assert calls == [("price?", "BIG PAGE BODY", "https://s.example/", "S")]
    assert out["answer"] == "42 EUR"
    assert "BIG PAGE BODY" not in json.dumps(out)


async def test_extract_surfaces_failed_read(store, handler, monkeypatch):
    from platform_core.browser import extract

    monkeypatch.setattr(extract, "extract_available", lambda: True)
    bad = json.dumps({"ok": False, "error": "tab gone"})
    async with panel(store, lambda d: bad):
        out = json.loads(await handler.invoke({"action": "extract", "question": "q"}))
    assert out["ok"] is False and out["error"] == "tab gone"


# --------------------------------------------------------------- flows


async def test_flows_lists_saved_flows(handler):
    assert json.loads(await handler.invoke({"action": "flows"})) == {"ok": True, "flows": []}


async def test_save_flow_validation(handler):
    out = json.loads(await handler.invoke({"action": "save_flow", "name": " "}))
    assert out == {"ok": False, "error": "save_flow requires a name"}
    out = json.loads(await handler.invoke({"action": "save_flow", "name": "f"}))
    assert "no recorded steps" in out["error"]


async def test_save_flow_drops_perception_and_redacts_typed_values(store, handler):
    answers = {"read": _ok(url="https://a.example/"), "click": _ok(), "type": _ok()}
    async with panel(store, lambda d: answers[d["action"]]):
        await handler.invoke({"action": "read"})
        await handler.invoke({"action": "click", "selector": "#go"})
        await handler.invoke({"action": "type", "selector": "#pw", "value": "hunter2"})
        out = json.loads(await handler.invoke({"action": "save_flow", "name": "login"}))
    assert out["ok"] is True
    assert out["steps_total"] == 3 and out["steps_state_changing"] == 2
    from platform_core.browser import flows

    saved = flows.load_flow("login")
    assert saved["surface"] == "ext"
    assert "hunter2" not in json.dumps(saved)
    assert saved["steps"][1]["needs_value"] is True
    listed = json.loads(await handler.invoke({"action": "flows"}))["flows"]
    assert [f["name"] for f in listed] == ["login"]


async def test_failed_and_meta_actions_are_not_recorded(store, handler):
    async with panel(store, lambda d: json.dumps({"ok": False, "error": "nope"})):
        await handler.invoke({"action": "click", "selector": "#x"})
    await handler.invoke({"action": "flows"})
    assert handler._recent_steps.get(SID) is None


async def test_recent_steps_bounded_to_100(store, handler):
    async with panel(store, lambda d: _ok()):
        for _ in range(105):
            await handler.invoke({"action": "scroll", "dy": 10})
    assert len(handler._recent_steps[SID]) == 100


async def test_replay_validation(handler):
    out = json.loads(await handler.invoke({"action": "replay", "name": ""}))
    assert out["error"] == "replay requires a flow name"
    out = json.loads(await handler.invoke({"action": "replay", "name": "ghost"}))
    assert "no saved flow named 'ghost'" in out["error"]


async def test_replay_rejects_other_surface(handler):
    from platform_core.browser import flows

    flows.save_flow("cdp-flow", "cdp", [{"action": "click", "args": {"selector": "#a"}}])
    out = json.loads(await handler.invoke({"action": "replay", "name": "cdp-flow"}))
    assert out["ok"] is False and "saved on surface 'cdp'" in out["error"]


async def test_replay_reexecutes_steps_through_the_panel(store, handler):
    from platform_core.browser import flows

    flows.save_flow(
        "two",
        "ext",
        [
            {"action": "click", "args": {"selector": "#a"}},
            {"action": "scroll", "args": {"dy": 50}},
        ],
    )
    async with panel(store, lambda d: _ok()) as p:
        out = json.loads(await handler.invoke({"action": "replay", "name": "two"}))
    assert [(r["action"], r["params"]) for r in p.of("page_request")] == [
        ("click", {"selector": "#a"}),
        ("scroll", {"dy": 50}),
    ]
    assert out["ok"] is True and out["executed"] == 2 and out["total"] == 2


async def test_replay_stops_at_first_failure(store, handler):
    from platform_core.browser import flows

    flows.save_flow(
        "stops",
        "ext",
        [
            {"action": "click", "args": {"selector": "#a"}},
            {"action": "scroll", "args": {"dy": 1}},
        ],
    )
    bad = json.dumps({"ok": False, "error": "gone"})
    async with panel(store, lambda d: bad) as p:
        out = json.loads(await handler.invoke({"action": "replay", "name": "stops"}))
    assert len(p.of("page_request")) == 1
    assert out["ok"] is False and out["executed"] == 0
    assert out["steps"][0]["error"] == "gone"


async def test_replay_stops_on_redacted_value_step(store, handler):
    from platform_core.browser import flows

    flows.save_flow("typed", "ext", [{"action": "type", "args": {"selector": "#p", "value": "s"}}])
    async with panel(store, lambda d: _ok()) as p:
        out = json.loads(await handler.invoke({"action": "replay", "name": "typed"}))
    assert p.of("page_request") == []
    assert out["ok"] is False and "needs a typed value" in out["steps"][0]["error"]


# ------------------------------------------------------ fill_login (hidden)


async def test_fill_login_is_callable_programmatically_with_its_params(store, handler):
    args = {
        "action": "fill_login",
        "site": "s.example",
        "username": "u",
        "password": "p",
        "user_selector": "#u",
        "pass_selector": "#p",
        "submit": True,
        "code": "ignored",
    }
    async with panel(store, lambda d: _ok()) as p:
        await handler.invoke(args)
    (req,) = p.of("page_request")
    assert req["action"] == "fill_login"
    assert req["params"] == {
        "site": "s.example",
        "username": "u",
        "password": "p",
        "user_selector": "#u",
        "pass_selector": "#p",
        "submit": True,
    }


async def test_fill_login_password_is_never_recorded_in_steps(store, handler):
    async with panel(store, lambda d: _ok()):
        await handler.invoke({"action": "fill_login", "site": "s", "username": "u", "password": "pw-secret"})
        await handler.invoke({"action": "save_flow", "name": "lg"})
    from platform_core.browser import flows

    assert "pw-secret" not in json.dumps(flows.load_flow("lg"))
