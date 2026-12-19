# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/settings — global (organization) configuration delivered to the workers.

Today: ``voice`` (STT/TTS). The value lives in ``global_settings`` and reaches the core
via the live state (``capability-state.json``, ``global`` section), where
``platform_core.config_file.apply_host_voice`` overlays it on the user's config.
Only the keys present are overlaid — the rest stays with the user.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from .auth import Principal
from .branding import validate_branding
from .capabilities import GLOBAL_AGENT_KEY, GLOBAL_BRANDING_KEY, GLOBAL_SEARCH_KEY, GLOBAL_VOICE_KEY
from .errors import ApiProblem

router = APIRouter(prefix="/admin/settings")


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


class RemoteSTT(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str | None = None
    api_key_env: str | None = None
    model: str | None = None


class TranscriptionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["local", "remote"] | None = None
    model: str | None = None
    language: str | None = None
    device: Literal["cpu", "cuda", "auto"] | None = None
    compute_type: str | None = None
    remote: RemoteSTT | None = None


class TTSSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    ack_enabled: bool | None = None
    ack_model: str | None = None
    voices_dir: str | None = None


class VoiceSettings(BaseModel):
    """Missing/``null`` key = the admin does not control it (follows the user)."""

    model_config = ConfigDict(extra="forbid")
    transcription: TranscriptionSettings | None = None
    tts: TTSSettings | None = None


def _clean(model: BaseModel | None) -> dict[str, Any]:
    if model is None:
        return {}
    out = model.model_dump(exclude_none=True)
    return {k: v for k, v in out.items() if v != {}}


def _refresh_all(request: Request) -> None:
    supervisor = getattr(request.app.state.platform, "supervisor", None)
    if supervisor is None:
        return
    for user in request.app.state.platform.store.list_users():
        supervisor.refresh_capability_state(str(user["id"]))


@router.get("/voice")
def get_voice(request: Request) -> dict[str, Any]:
    _master(request)
    return request.app.state.platform.store.get_global_setting(GLOBAL_VOICE_KEY) or {}


@router.put("/voice")
def put_voice(payload: VoiceSettings, request: Request) -> dict[str, Any]:
    _master(request)
    value: dict[str, Any] = {}
    stt = _clean(payload.transcription)
    if stt:
        value["transcription"] = stt
    tts = _clean(payload.tts)
    if tts:
        value["tts"] = tts
    request.app.state.platform.store.set_global_setting(GLOBAL_VOICE_KEY, value)
    _refresh_all(request)
    return value


class SearchProvider(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(min_length=1, max_length=40)
    key_env: str = ""
    timeout: float = Field(default=10.0, gt=0, le=120)


class SearchSettings(BaseModel):
    """Web search: missing = the user decides; ``providers`` replaces the list."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    strategy: str | None = None
    providers: list[SearchProvider] | None = None


@router.get("/search")
def get_search(request: Request) -> dict[str, Any]:
    _master(request)
    return request.app.state.platform.store.get_global_setting(GLOBAL_SEARCH_KEY) or {}


@router.put("/search")
def put_search(payload: SearchSettings, request: Request) -> dict[str, Any]:
    _master(request)
    value = payload.model_dump(exclude_none=True)
    request.app.state.platform.store.set_global_setting(GLOBAL_SEARCH_KEY, value)
    _refresh_all(request)
    return value


class AgentLimits(BaseModel):
    """Agent limits fixed by the organization (temperature stays personal)."""

    model_config = ConfigDict(extra="forbid")
    max_iterations: int | None = Field(default=None, ge=1, le=200)
    max_iterations_scheduled: int | None = Field(default=None, ge=0, le=1000)
    card_max_iterations: int | None = Field(default=None, ge=1, le=1000)
    card_max_retries: int | None = Field(default=None, ge=0, le=10)
    auto_compact_threshold_pct: int | None = Field(default=None, ge=20, le=100)
    auto_continue_max: int | None = Field(default=None, ge=0, le=10)
    empty_retry_max: int | None = Field(default=None, ge=0, le=5)
    prompt_cache: bool | None = None
    history_recall: bool | None = None


@router.get("/agent")
def get_agent(request: Request) -> dict[str, Any]:
    _master(request)
    return request.app.state.platform.store.get_global_setting(GLOBAL_AGENT_KEY) or {}


@router.put("/agent")
def put_agent(payload: AgentLimits, request: Request) -> dict[str, Any]:
    _master(request)
    value = payload.model_dump(exclude_none=True)
    request.app.state.platform.store.set_global_setting(GLOBAL_AGENT_KEY, value)
    _refresh_all(request)
    return value


@router.get("/branding")
def get_branding(request: Request) -> dict[str, Any]:
    _master(request)
    return request.app.state.platform.store.get_global_setting(GLOBAL_BRANDING_KEY) or {}


@router.put("/branding")
async def put_branding(request: Request) -> dict[str, Any]:
    _master(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    value = validate_branding(body)
    request.app.state.platform.store.set_global_setting(GLOBAL_BRANDING_KEY, value)
    _refresh_all(request)
    return value
