# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Graph client: what is retried, and SharePoint links."""

from __future__ import annotations

import httpx
import pytest
from fastapi import Request

from nexus_platform_server import graph as g
from nexus_platform_server.errors import ApiProblem, api_problem_handler


def _client(answers: list[httpx.Response], calls: list[str]) -> g.GraphClient:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return answers.pop(0)

    async def token() -> str:
        return "t"

    return g.GraphClient(httpx.AsyncClient(transport=httpx.MockTransport(handle)), tenant="t", client_id="c",
                         client_secret="", login_host="https://l", graph_base="https://g/v1.0", token_provider=token)


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    out: list[float] = []

    async def sleep(s: float) -> None:
        out.append(s)

    monkeypatch.setattr(g.asyncio, "sleep", sleep)
    return out


def _r(status: int, retry_after: str | None = None) -> httpx.Response:
    return httpx.Response(status, json={}, headers={"retry-after": retry_after} if retry_after else {})


async def test_reads_retry_transient_failures(waits: list[float]) -> None:
    calls: list[str] = []
    assert (await _client([_r(429, "3"), _r(503), _r(200)], calls).request("GET", "/x")).status_code == 200
    assert waits == [3.0, 2.0] and len(calls) == 3


async def test_retries_are_bounded(waits: list[float]) -> None:
    calls: list[str] = []
    assert (await _client([_r(504)] * 9, calls).request("GET", "/x")).status_code == 504
    assert len(calls) == 3
    calls.clear()
    waits.clear()
    assert (await _client([_r(429, "600")] * 9, calls).request("GET", "/x")).status_code == 429
    assert len(calls) == 1 and waits == []  # waiting less than asked would be pointless
    calls.clear()
    assert (await _client([_r(404)] * 9, calls).request("GET", "/x")).status_code == 404
    assert len(calls) == 1


@pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
async def test_writes_are_never_repeated(waits: list[float], method: str) -> None:
    calls: list[str] = []
    assert (await _client([_r(503)] * 9, calls).request(method, "/x", json={})).status_code == 503
    assert calls == [method] and waits == []


@pytest.mark.parametrize(("text", "ref"), [
    ("https://c.sharepoint.com/sites/Legal/Docs/a.docx", "c.sharepoint.com:/sites/Legal"),
    ("c.sharepoint.com/teams/Ops", "c.sharepoint.com:/teams/Ops"),
    ("https://c.sharepoint.com/:f:/s/Legal/EabC?e=1", "c.sharepoint.com:/sites/Legal"),
    ("https://c.sharepoint.com/:w:/r/sites/Legal/_layouts/15/Doc.aspx", "c.sharepoint.com:/sites/Legal"),
    ("https://c.sharepoint.com/sites/A%20B", "c.sharepoint.com:/sites/A%20B"),
    ("https://c.sharepoint.com/", "c.sharepoint.com"),
    ("https://c.sharepoint.com/sites/..%2f..%2fme", ""),
    ("https://evil.com/sites/x", ""), ("operational", ""), ("legal team", ""), ("http://[", ""),
])
def test_site_ref_from_link(text: str, ref: str) -> None:
    assert g.site_ref_from_link(text) == ref


@pytest.mark.parametrize(("path", "status", "sent"), [
    ("/api/x", 502, 503), ("/api/x", 504, 503), ("/api/x", 409, 409), ("/internal/m365/x", 502, 502)])
async def test_edge_proxies_do_not_hide_the_error_code(path: str, status: int, sent: int) -> None:
    req = Request({"type": "http", "method": "GET", "path": path, "headers": [], "server": ("h", 80), "scheme": "http", "query_string": b""})
    r = await api_problem_handler(req, ApiProblem(status, "d", code="c"))
    assert r.status_code == sent and b'"c"' in r.body
