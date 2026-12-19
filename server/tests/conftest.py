# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared fixtures for the gateway tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from nexus_platform_server.config import PlatformConfig, ModelEntry

from fake_llm import make_fake_llm

FAKE_KEY_ENV = "PLATFORM_TEST_UPSTREAM_KEY"
FAKE_UPSTREAM_KEY = "up-stream-key"


def make_config(
    data_dir: Path,
    *,
    models: list[dict[str, Any]] | None = None,
    gateway_url: str = "http://127.0.0.1:18999",
    idle_secs: int = 1800,
    sweep_secs: int = 30,
    spawn_timeout_secs: int = 150,
    bridge_tools: list[str] | None = None,
) -> PlatformConfig:
    entries = {}
    default_model = None
    for m in models or []:
        entry = ModelEntry(
            name=m["name"],
            base_url=m["base_url"],
            api_key_env=m.get("api_key_env", FAKE_KEY_ENV),
            upstream_model=m.get("model", "fake-upstream"),
            input_price_per_mtok=m.get("input_price_per_mtok", 30.0),
            output_price_per_mtok=m.get("output_price_per_mtok", 30.0),
            default=bool(m.get("default", False)),
        )
        entries[entry.name] = entry
        if entry.default:
            default_model = entry.name
    if default_model is None and entries:
        default_model = next(iter(entries))
    return PlatformConfig(
        data_dir=data_dir,
        gateway_base_url=gateway_url,
        jwt_ttl_minutes=30,
        worker_idle_secs=idle_secs,
        worker_cap=16,
        spawn_timeout_secs=spawn_timeout_secs,
        sweep_secs=sweep_secs,
        seed_skills=None,
        bridge_tools=bridge_tools or [],
        default_model=default_model,
        models=entries,
    )


@pytest.fixture
def app_config(tmp_path: Path) -> PlatformConfig:
    return make_config(tmp_path / "platform")


async def serve_fake_llm(calls: list, **kwargs: Any) -> tuple[uvicorn.Server, int]:
    """in-process uvicorn on an ephemeral port — the subprocess gateway reaches it via TCP."""
    config = uvicorn.Config(
        make_fake_llm(calls, **kwargs), host="127.0.0.1", port=0, log_level="error"
    )
    server = uvicorn.Server(config)
    asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, int(port)  # type: ignore[union-attr]


async def stop_fake_llm(server: uvicorn.Server) -> None:
    server.should_exit = True
    await asyncio.sleep(0.1)


def free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class GatewayProcess:
    def __init__(self, proc: Any, port: int, data_dir: Path) -> None:
        self.proc = proc
        self.port = port
        self.data_dir = data_dir
        self.base = f"http://127.0.0.1:{port}"

    def client(self, token: str | None = None) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.AsyncClient(base_url=self.base, headers=headers, timeout=240.0)


async def wait_healthz(base: str, timeout: float = 30.0) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=5.0) as client:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                resp = await client.get("/healthz")
                if resp.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.3)
        raise RuntimeError("gateway didn't become healthy")


def sse_frames(content: str) -> list[dict[str, Any]]:
    """Tolerant parsing of SSE frames (event:/data: or raw JSON)."""
    frames: list[dict[str, Any]] = []
    for block in content.split("\n\n"):
        data_lines = [
            line[5:].strip() for line in block.splitlines() if line.startswith("data:")
        ]
        raw = "\n".join(data_lines) if data_lines else block.strip()
        if not raw or raw == "KEEPALIVE":
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict):
            frames.append(obj)
    return frames


async def stream_chat(
    client: httpx.AsyncClient, message: str, session_id: str | None = None, model: str | None = None
) -> tuple[list[dict[str, Any]], str]:
    payload: dict[str, Any] = {"message": message, "surface": "web"}
    if session_id:
        payload["session_id"] = session_id
    if model:
        payload["model"] = model
    frames: list[dict[str, Any]] = []
    async with client.stream("POST", "/api/chat/stream", json=payload) as resp:
        if resp.status_code != 200:
            text = (await resp.aread()).decode("utf-8", "replace")
            return [{"status": resp.status_code, "error": text}], ""
        raw = ""
        async for chunk in resp.aiter_text():
            raw += chunk
        frames = sse_frames(raw)
    sid = ""
    for frame in frames:
        if frame.get("session_id"):
            sid = str(frame["session_id"])
            break
        data = frame.get("data")
        if isinstance(data, dict) and data.get("session_id"):
            sid = str(data["session_id"])
            break
    return frames, sid
