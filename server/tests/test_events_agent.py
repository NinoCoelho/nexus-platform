# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The agent's tool against the real gateway routes."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from enterprise_fakes import bootstrap_master, make_app, make_user
from platform_core.connections import openapi_adapter
from platform_core.tools.event_queue_tool import handle_event_queue_tool


async def test_tool_reaches_only_its_own_users_queue(tmp_path, monkeypatch) -> None:
    app = make_app(tmp_path)
    master = await bootstrap_master(app)
    await make_user(app, master, "ana@corp.com")
    await make_user(app, master, "bob@corp.com")
    platform = app.state.platform
    ana, bob = (platform.store.get_user_by_email(e)["id"] for e in ("ana@corp.com", "bob@corp.com"))
    for uid in (ana, bob):
        platform.events.put("m365", uid, "mail.received", {"id": "m", "subject": f"of {uid}"}, "k")
    for event in platform.events.due_events():
        platform.events.set_matched(event["id"], event["user_id"], ["a", "b"], missed=True)
    monkeypatch.setattr(platform.supervisor, "get_by_token",
                        lambda token: SimpleNamespace(user_id=ana) if token == "ana-token" else None)
    monkeypatch.setattr(platform.store, "get_plan", lambda _pid: {"flags_json": '{"can_workflows": true}'})
    monkeypatch.setenv("NEXUS_PLATFORM_GATEWAY_URL", "http://gateway")
    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", "ana-token")

    async def yes(_args):
        return SimpleNamespace(answer="Yes", timed_out=False)

    monkeypatch.setattr(openapi_adapter, "_APPROVER", SimpleNamespace(invoke=yes))

    async def call(**args):
        return json.loads(await handle_event_queue_tool(
            args, lambda: SimpleNamespace(allowed=lambda: True), transport=httpx.ASGITransport(app=app)))

    listed = await call(action="list")
    assert listed["states"] == {"failed": 2} and {i["title"] for i in listed["items"]} == {f"of {ana}"}
    bobs = [d["id"] for d in platform.events.deliveries(bob)]
    assert (await call(action="retry", ids=bobs))["count"] == 0
    assert await call(action="retry", error_code="missed") == {"ok": True, "count": 2}
    assert [d["state"] for d in platform.events.deliveries(ana)] == ["pending", "pending"]
    assert [d["state"] for d in platform.events.deliveries(bob)] == ["failed", "failed"]

    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", "wrong")
    assert (await call(action="list"))["ok"] is False
