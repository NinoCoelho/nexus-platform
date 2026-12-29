# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``POST /webhook/{token}``: the public entry of workflow webhooks.

No session: the unguessable token is the credential (only its hash is stored here). The body
is queued untouched and reaches the workflow as data. Served by the gateway and, when it is
given an address, by the producer process."""

from __future__ import annotations

import collections
import hashlib
import json
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .turns import Turn, always

MAX_BODY = 256 * 1024
PER_MINUTE = 60
_KEY_HEADERS = ("idempotency-key", "x-github-delivery", "x-request-id")
_TOKEN_RE = re.compile(r"^[a-f0-9]{32}$")


async def _body(request: Request) -> bytes:
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            raise HTTPException(status_code=413, detail="payload too large")
    return data


def router(events: Any, users: Any, turn: Turn = always) -> APIRouter:
    api = APIRouter()
    hits: dict[str, collections.deque[float]] = {}

    @api.post("/webhook/{token}", status_code=202)
    async def receive(token: str, request: Request) -> dict[str, bool]:
        unknown = HTTPException(status_code=404, detail="unknown webhook token")
        if not _TOKEN_RE.match(token):
            raise unknown
        digest = hashlib.sha256(token.encode()).hexdigest()
        with turn() as mine:
            if not mine:  # a restore holds the home: the sender retries
                raise HTTPException(status_code=503, detail="unavailable")
            found = events.webhook(digest)
            user = users.get_user(found["user_id"]) if found else None
            if found is None or user is None or user.get("status") != "active":
                raise unknown
            now, seen = time.monotonic(), hits.setdefault(digest, collections.deque())
            while seen and now - seen[0] >= 60:
                seen.popleft()
            if len(seen) >= PER_MINUTE:
                raise HTTPException(status_code=429, detail="too many requests", headers={"Retry-After": "60"})
            seen.append(now)
            raw = await _body(request)
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                body = {"raw": raw.decode("utf-8", errors="replace")}
            sent = next((request.headers[h] for h in _KEY_HEADERS if request.headers.get(h)), "")
            wid = found["workflow_id"]
            key = f"{wid}:{sent[:200]}" if sent else uuid.uuid4().hex
            events.put("webhook", found["user_id"], "received", {"workflow": wid, "body": body}, key)
        return {"ok": True}

    return api

