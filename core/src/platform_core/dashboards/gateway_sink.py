# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""GatewaySink: pushes dashboard snapshots to the gateway's ingestion endpoint.

``PUT {base}/dashboards-pub/{slug}`` (snapshot JSON) and ``DELETE`` on unpublish,
authenticated with the instance token. Nothing is raised: every call returns a
``SinkResult`` (ok / status / code / retryable) so callers can surface refusals.
Only 5xx / network errors are retried here (bounded, exponential backoff) and
flagged ``retryable``; 4xx are final. The token is never logged.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

import httpx

from .publisher import SinkResult

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0
MAX_ATTEMPTS = 3
BACKOFF_BASE = 0.5


class GatewaySink:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
        max_attempts: int = MAX_ATTEMPTS,
        backoff: float = BACKOFF_BASE,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self._transport = transport
        self._timeout = timeout
        self._max_attempts = max(1, max_attempts)
        self._backoff = backoff

    async def push(self, snapshot: dict[str, Any]) -> SinkResult:
        slug = str(snapshot.get("slug") or "")
        if not slug:
            log.warning("gateway sink: snapshot without slug, skipped")
            return SinkResult(False, code="invalid_snapshot", message="snapshot without slug")
        return await self._send("PUT", slug, json=snapshot)

    async def unpublish(self, slug: str) -> SinkResult:
        return await self._send("DELETE", slug)

    async def _send(self, method: str, slug: str, *, json: Any = None) -> SinkResult:
        url = f"{self._base}/dashboards-pub/{quote(slug, safe='')}"
        headers = {"Authorization": f"Bearer {self._token}"}
        res = SinkResult(False, code="network_error", retryable=True)
        for attempt in range(1, self._max_attempts + 1):
            try:
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout
                ) as client:
                    resp = await client.request(method, url, headers=headers, json=json)
            except httpx.HTTPError as e:
                res = SinkResult(False, code="network_error", message=type(e).__name__, retryable=True)
            except Exception as e:  # noqa: BLE001 — never take the worker down
                log.exception("gateway sink %s %s failed unexpectedly", method, slug)
                return SinkResult(False, code="sink_error", message=type(e).__name__)
            else:
                code, msg, body = _parse(resp)
                st = resp.status_code
                if st < 400 or (method == "DELETE" and st == 404):  # delete is idempotent
                    return SinkResult(
                        True, st,
                        url=body.get("url") if isinstance(body.get("url"), str) else None,
                        version=body.get("version") if isinstance(body.get("version"), int) else None,
                    )
                if st < 500:
                    log.warning("gateway sink %s %s rejected: HTTP %s %s", method, slug, st, code or msg)
                    return SinkResult(False, st, code or f"http_{st}", msg)
                res = SinkResult(False, st, code or f"http_{st}", msg, retryable=True)
            if attempt >= self._max_attempts:
                log.warning("gateway sink %s %s gave up after %d attempts: %s",
                            method, slug, attempt, res.code)
                return res
            log.info("gateway sink %s %s retry %d (%s)", method, slug, attempt, res.code)
            await asyncio.sleep(self._backoff * 2 ** (attempt - 1))
        return res


def _parse(resp: httpx.Response) -> tuple[str, str, dict[str, Any]]:
    """(code, message, body) from a gateway response; tolerant of non-JSON bodies."""
    try:
        body = resp.json()
    except ValueError:
        return "", "", {}
    if not isinstance(body, dict):
        return "", "", {}
    d = body.get("detail", body)
    if isinstance(d, dict):
        return str(d.get("code") or body.get("code") or ""), str(d.get("message") or "")[:200], body
    return str(body.get("code") or ""), str(d)[:200], body


__all__ = ["GatewaySink"]
