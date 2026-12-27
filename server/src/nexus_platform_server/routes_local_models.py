# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``/admin/local-models`` — only in the standalone Mac app (registered by ``create_app``)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .errors import ApiProblem
from .local_models import LocalModelError, LocalModels
from .routes_providers import _master

router = APIRouter(prefix="/admin/local-models")


class LinkPayload(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


def _service(request: Request) -> LocalModels:
    _master(request)
    return request.app.state.platform.local_models


@contextmanager
def _problems() -> Iterator[None]:
    try:
        yield
    except LocalModelError as exc:
        raise ApiProblem(exc.status, exc.message, code=exc.code) from exc


@router.get("")
def list_local_models(request: Request) -> dict[str, Any]:
    return _service(request).view()


async def _choose_folder() -> str | None:
    """The macOS folder picker: a web page never learns the path of a folder. None = cancelled."""
    script = 'tell current application to activate\nPOSIX path of (choose folder)'
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript", "-e", script, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await proc.communicate()
    finally:
        if proc.returncode is None:
            proc.kill()
    return out.decode().strip() or None


@router.post("/choose")
async def choose(request: Request) -> dict[str, str | None]:
    _service(request)
    return {"path": await _choose_folder()}


@router.post("/link")
def link(payload: LinkPayload, request: Request) -> dict[str, Any]:
    service = _service(request)
    with _problems():
        service.link(payload.path)
    return service.view()


@router.post("/unload")
async def unload(request: Request) -> dict[str, Any]:
    service = _service(request)
    await service.unload()
    return service.view()


@router.post("/{model_id}/download")
def download(model_id: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    with _problems():
        service.download(model_id)
    return service.view()


@router.post("/{model_id}/cancel")
def cancel(model_id: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    service.cancel(model_id)
    return service.view()


@router.post("/{model_id}/use")
def use(model_id: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    with _problems():
        service.use(model_id)
    return service.view()


@router.delete("/{model_id}")
async def remove(model_id: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    with _problems():
        await service.remove(model_id)
    return service.view()
