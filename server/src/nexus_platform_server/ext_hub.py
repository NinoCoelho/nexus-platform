# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Fila de comandos da extensão Chrome (page tool remoto), escopada por usuário.

O worker NÃO executa a tool ``page`` (invariante nº 1): com ``page`` em
``bridge_tools`` ela volta como proxy stub e o gateway a despacha aqui. A
extensão do usuário (painel lateral) puxa comandos por long-poll
(``GET /ext/commands``) e devolve o resultado (``POST /ext/results``).

Garantias: um comando só é entregue ao próprio dono; um resultado só é aceito
do dono do comando; presença = último poll recente; nada fica parado — o
despacho expira por timeout e o comando sai da fila.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

PRESENCE_TTL = 45.0  # s sem poll = extensão ausente
MAX_QUEUE = 16  # comandos pendentes por usuário
MAX_PAGE_TIMEOUT_MS = 300_000

# Ações que alteram a página — a extensão exige confirmação do usuário no
# painel (a política vale NO CLIENTE; o servidor só rotula).
MUTABLE_ACTIONS = frozenset({"click", "type", "navigate", "js"})
READ_ACTIONS = frozenset(
    {
        "read", "transcript", "find_element", "inspect_element", "viewport_info",
        "page_signature", "interactive_map", "screenshot", "scroll",
    }
)
# Dependem de estado do núcleo local (fluxos salvos, modelo auxiliar): fora do
# escopo da extensão remota.
UNSUPPORTED_ACTIONS = frozenset({"save_flow", "replay", "flows", "extract"})


class ExtOffline(Exception):
    pass


class ExtBusy(Exception):
    pass


class ExtTimeout(Exception):
    pass


class ExtensionHub:
    def __init__(self) -> None:
        self._queues: dict[str, list[dict[str, Any]]] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._seen: dict[str, dict[str, float]] = {}
        self._pending: dict[str, tuple[str, asyncio.Future]] = {}

    # --- presença ----------------------------------------------------------
    def touch(self, user_id: str, client_id: str) -> None:
        self._seen.setdefault(user_id, {})[client_id or "default"] = time.monotonic()

    def connected(self, user_id: str) -> bool:
        now = time.monotonic()
        seen = self._seen.get(user_id) or {}
        for cid in [c for c, t in seen.items() if now - t > PRESENCE_TTL]:
            seen.pop(cid, None)
        return bool(seen)

    # --- worker -> extensão ------------------------------------------------
    async def dispatch(self, user_id: str, args: dict[str, Any], timeout_ms: int) -> dict[str, Any]:
        if not self.connected(user_id):
            raise ExtOffline()
        queue = self._queues.setdefault(user_id, [])
        if len(queue) >= MAX_QUEUE:
            raise ExtBusy()
        cmd_id = uuid.uuid4().hex
        action = str(args.get("action") or "")
        cmd = {
            "id": cmd_id,
            "args": args,
            "mutable": action in MUTABLE_ACTIONS or action not in READ_ACTIONS,
            "timeout_ms": min(max(timeout_ms, 1000), MAX_PAGE_TIMEOUT_MS),
        }
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[cmd_id] = (user_id, fut)
        queue.append(cmd)
        self._event(user_id).set()
        try:
            return await asyncio.wait_for(fut, timeout=cmd["timeout_ms"] / 1000.0)
        except asyncio.TimeoutError:
            raise ExtTimeout() from None
        finally:
            self._pending.pop(cmd_id, None)
            q = self._queues.get(user_id)
            if q and cmd in q:
                q.remove(cmd)

    # --- extensão -> gateway ----------------------------------------------
    async def poll(self, user_id: str, client_id: str, wait_s: float) -> list[dict[str, Any]]:
        self.touch(user_id, client_id)
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            queue = self._queues.get(user_id)
            if queue:
                batch, self._queues[user_id] = list(queue), []
                return batch
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            event = self._event(user_id)
            event.clear()
            try:
                await asyncio.wait_for(event.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                self.touch(user_id, client_id)
                return []

    def submit(self, user_id: str, cmd_id: str, payload: dict[str, Any]) -> bool:
        entry = self._pending.get(cmd_id)
        if entry is None or entry[0] != user_id or entry[1].done():
            return False
        entry[1].set_result(payload)
        return True

    def _event(self, user_id: str) -> asyncio.Event:
        return self._events.setdefault(user_id, asyncio.Event())
