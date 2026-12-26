# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The worker declares its Microsoft 365 triggers to the gateway and logs a refusal."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import httpx

from platform_core.server.workflow_wiring import _connect_m365_declaration


async def test_refused_declaration_is_logged(monkeypatch, caplog):
    monkeypatch.setenv("NEXUS_PLATFORM_GATEWAY_URL", "http://gw")
    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", "tok-secret")
    monkeypatch.setenv("NEXUS_PLATFORM_M365", "1")
    answers = [422, 200]
    transport = httpx.MockTransport(lambda r: httpx.Response(answers.pop(0), json={"error": "needs a valid drive_id"}))
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=transport, **kw))
    svc = SimpleNamespace(m365_wants=lambda: [{"event": "file.changed"}], on_triggers_changed=None)

    async def settle(left: int) -> None:
        for _ in range(200):
            if len(answers) == left:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)

    with caplog.at_level(logging.WARNING, logger="platform_core"):
        _connect_m365_declaration(svc)
        await settle(1)
        assert "422" in caplog.text and "needs a valid drive_id" in caplog.text
        assert "tok-secret" not in caplog.text
        caplog.clear()
        svc.on_triggers_changed()
        await settle(0)
    assert caplog.text == ""
