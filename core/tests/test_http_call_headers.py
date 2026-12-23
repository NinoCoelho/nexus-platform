# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""http_call: `headers` shapes the model may send are normalized, never crash httpx."""

from __future__ import annotations

import httpx
import pytest

from platform_core.tools import http_call
from platform_core.tools.http_call import HttpCallHandler, HttpResult, _normalize_headers


@pytest.mark.parametrize("raw,expected", [
    (None, {}),
    ({}, {}),
    ({"Accept": "application/json"}, {"Accept": "application/json"}),
    (["Accept: application/json"], {"Accept": "application/json"}),
    ([["Authorization", "Bearer x"]], {"Authorization": "Bearer x"}),
    ('{"X-A": "1"}', {"X-A": "1"}),
    ("X-A: 1", {"X-A": "1"}),
    ({"X-N": 5}, {"X-N": "5"}),
])
def test_normalize_ok(raw, expected):
    assert _normalize_headers(raw) == expected


@pytest.mark.parametrize("raw", [["Accept"], [["A"]], 42, {"A": {"b": 1}}, [1]])
def test_normalize_rejects(raw):
    assert isinstance(_normalize_headers(raw), HttpResult)


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [
    {"Authorization": "Bearer abc"}, ["Authorization: Bearer abc"], [["Authorization", "Bearer abc"]],
])
async def test_invoke_sends_header(monkeypatch, raw):
    monkeypatch.setattr(http_call, "_check_url", lambda url: None)
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json={"ok": True})

    h = HttpCallHandler()
    h._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    res = await h.invoke({"method": "GET", "url": "https://example.com/x", "headers": raw})
    assert res.ok and seen["auth"] == "Bearer abc"


@pytest.mark.asyncio
async def test_invoke_garbage_headers_clean_error():
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": "https://example.com/x", "headers": ["Accept"]})
    assert not res.ok and "headers" in (res.error or "")


@pytest.mark.asyncio
async def test_placeholder_in_header_resolves(monkeypatch):
    monkeypatch.setattr(http_call, "_check_url", lambda url: None)
    monkeypatch.setenv("MY_TEST_TOKEN", "tok123")
    seen = {}

    def handler(req):
        seen["a"] = req.headers.get("authorization")
        return httpx.Response(200, text="ok")

    h = HttpCallHandler()
    h._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    res = await h.invoke({"method": "GET", "url": "https://example.com",
                          "headers": ["Authorization: Bearer $MY_TEST_TOKEN"]})
    assert res.ok and seen["a"] == "Bearer tok123"
