# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Helpers compartilhados da suíte E2E (bloco A, item 5).

Tudo roda em diretório temporário + porta livre: gateway real em subprocesso,
worker real spawnado por ele, LLM upstream FAKE (``fake_llm.py``, ASGI local)
e satélite FAKE (WebSocket de teste). Nenhuma chamada externa, nenhum custo,
nenhum contato com ``~/.nexus-platform`` nem com a porta 18900.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from conftest import stream_chat
from test_smoke_two_users import _start_gateway, _stop_gateway  # noqa: F401  (re-export)

PASSWORD = "pw-e2e-123456"

# Seed enxuto do deployment (espelha [workers].seed_skills do platform.toml).
SEED = (
    "nexus,skill-builder,ontology-curator,web-research,web-scrape,deep-research,"
    "parallel-research,coding-agents,code-review-local,chrome-devtools,markitdown,"
    "summarize-file,data-scripting,scripting-plan,project-kanban,brainstorm"
)


async def master_token(gw) -> str:
    async with gw.client() as anon:
        boot = await anon.post(
            "/auth/bootstrap", json={"email": "root@corp.com", "password": PASSWORD}
        )
        assert boot.status_code == 200, boot.text
        return str(boot.json()["token"])


async def invite_and_accept(gw, master: str, email: str, plan_id: str) -> tuple[str, str]:
    """convite → cadastro (/auth/accept) → login. Devolve (token, user_id)."""
    async with gw.client(master) as m:
        inv = await m.post(
            "/admin/invites", json={"email": email, "plan_id": plan_id, "ttl_hours": 24}
        )
        assert inv.status_code in (200, 201), inv.text
        token = inv.json()["token"]
    async with gw.client() as anon:
        acc = await anon.post("/auth/accept", json={"token": token, "password": PASSWORD})
        assert acc.status_code == 200, acc.text
        # convite é uso único
        again = await anon.post("/auth/accept", json={"token": token, "password": "outra-senha"})
        assert again.status_code == 400, again.text
        login = await anon.post("/auth/login", json={"email": email, "password": PASSWORD})
        assert login.status_code == 200, login.text
        wrong = await anon.post("/auth/login", json={"email": email, "password": "errada"})
        assert wrong.status_code == 401
    async with gw.client(master) as m:
        users = (await m.get("/admin/users")).json()
    uid = next(str(u["id"]) for u in users if u["email"] == email)
    return str(login.json()["token"]), uid


def tool_messages(gw, since: int = 0) -> list[str]:
    """Conteúdo de todo role=tool que chegou ao LLM fake desde a chamada ``since``."""
    out: list[str] = []
    for call in gw.fake_calls[since:]:
        for msg in call.get("messages") or []:
            if msg.get("role") == "tool":
                out.append(str(msg.get("content")))
    return out


def system_prompts(gw, since: int = 0) -> list[str]:
    return [
        str(m.get("content") or "")
        for call in gw.fake_calls[since:]
        for m in (call.get("messages") or [])
        if m.get("role") == "system"
    ]


async def answer_pending(gw, token: str, sid: str, turn: asyncio.Task, needle: str) -> dict[str, Any]:
    """HITL: espera o ask_user aparecer como pendente, responde 'yes' e devolve o pendente."""
    async with gw.client(token) as poller:
        for _ in range(600):
            if turn.done():
                break
            r = await poller.get(f"/api/chat/{sid}/pending")
            pending = r.json().get("pending") if r.status_code == 200 else None
            if pending and needle in pending["prompt"]:
                ans = await poller.post(
                    f"/api/chat/{sid}/respond",
                    json={"request_id": pending["request_id"], "answer": "yes"},
                )
                assert ans.status_code == 204, ans.text
                return pending
            await asyncio.sleep(0.5)
    raise AssertionError("o ask_user nunca apareceu como pendente")


__all__ = [
    "PASSWORD", "SEED", "stream_chat", "json", "master_token", "invite_and_accept",
    "tool_messages", "system_prompts", "answer_pending",
]
