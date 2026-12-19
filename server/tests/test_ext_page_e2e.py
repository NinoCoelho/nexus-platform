# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E da extensão remota: o agente chama `page` → worker (stub do bridge) →
gateway → fila /ext/commands → "extensão" (o teste) → /ext/results → agente.
Gateway e worker reais, LLM fake com script agêntico."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from conftest import stream_chat
from test_smoke_two_users import _start_gateway, _stop_gateway


async def _token(gw, email: str) -> str:
    async with gw.client() as anon:
        boot = await anon.post("/auth/bootstrap", json={"email": email, "password": "pw123456"})
        if boot.status_code == 200:
            return str(boot.json()["token"])
        return str((await anon.post("/auth/login", json={"email": email, "password": "pw123456"})).json()["token"])


async def test_page_tool_roundtrip_through_extension_queue(tmp_path: Path) -> None:
    gw = await _start_gateway(
        tmp_path,
        tool_script=[
            {"tool": "page", "arguments": {"action": "read"}},
            {"content": "resumo-da-pagina-ok"},
        ],
        bridge_tools=["page"],
    )
    try:
        token = await _token(gw, "m@corp.com")
        ext = {"Authorization": f"Bearer {token}"}
        seen: dict = {}

        async def fake_extension() -> None:
            async with gw.client(token) as c:
                await c.get("/ext/ping?client=t1")
                for _ in range(60):
                    r = await c.get("/ext/commands?wait=2&client=t1")
                    cmds = r.json()["commands"]
                    if cmds:
                        seen.update(cmds[0])
                        await c.post(
                            "/ext/results",
                            json={
                                "id": cmds[0]["id"],
                                "ok": True,
                                "result": {"ok": True, "title": "Página de teste", "text": "SEGREDO-DA-PAGINA"},
                            },
                        )
                        return

        ext_task = asyncio.create_task(fake_extension())
        async with gw.client(token) as chat:
            frames, _sid = await stream_chat(chat, "resuma esta página")
        await ext_task
        assert seen["args"]["action"] == "read" and seen["mutable"] is False
        text = json.dumps(frames, ensure_ascii=False)
        assert "resumo-da-pagina-ok" in text
        # o resultado da extensão chegou ao modelo na 2ª chamada
        assert "SEGREDO-DA-PAGINA" in json.dumps(gw.fake_calls, ensure_ascii=False)  # type: ignore[attr-defined]
    finally:
        await _stop_gateway(gw)


async def test_page_tool_without_extension_returns_clear_error(tmp_path: Path) -> None:
    gw = await _start_gateway(
        tmp_path,
        tool_script=[
            {"tool": "page", "arguments": {"action": "read"}},
            {"content": "ok-sem-extensao"},
        ],
        bridge_tools=["page"],
    )
    try:
        token = await _token(gw, "m@corp.com")
        async with gw.client(token) as chat:
            frames, _ = await stream_chat(chat, "resuma esta página")
        assert "ok-sem-extensao" in json.dumps(frames, ensure_ascii=False)
        assert "extension_offline" in json.dumps(gw.fake_calls, ensure_ascii=False)  # type: ignore[attr-defined]
    finally:
        await _stop_gateway(gw)
