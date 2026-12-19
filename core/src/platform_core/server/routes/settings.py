# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Routes for settings: GET/POST /settings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from ..deps import get_settings_store, get_sessions
from ..events import SessionEvent
from ..schemas import SettingsPayload
from ..session_store import SessionStore
from ..settings import SettingsStore

router = APIRouter()

_NEXUS_CHANNEL = "__nexus__"


@router.get("/settings", response_model=SettingsPayload)
async def get_settings(store: SettingsStore = Depends(get_settings_store)) -> SettingsPayload:
    s = store.get()
    from ... import host_policy

    return SettingsPayload(
        yolo_mode=s.yolo_mode and host_policy.feature_allowed("can_yolo_session"),
        yolo_scheduled=s.yolo_scheduled and host_policy.feature_allowed("can_yolo_jobs"),
        ui_mode=s.ui_mode,
    )


@router.post("/settings", response_model=SettingsPayload)
async def update_settings(
    body: SettingsPayload,
    store: SettingsStore = Depends(get_settings_store),
    sessions: SessionStore = Depends(get_sessions),
) -> SettingsPayload:
    """Partial update: fields omitted in the body keep their
    current value. Returns the full post-update snapshot so the UI
    can reconcile with whatever the server actually accepted."""
    changes = {
        key: value
        for key, value in body.model_dump(exclude_unset=True).items()
        if value is not None
    }
    # O grupo do usuário pode bloquear YOLO: nunca persiste `true` se negado.
    from ... import host_policy

    if not host_policy.feature_allowed("can_yolo_session"):
        changes.pop("yolo_mode", None)
    if not host_policy.feature_allowed("can_yolo_jobs"):
        changes.pop("yolo_scheduled", None)
    try:
        updated = store.update(**changes)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    if changes:
        try:
            sessions.publish(
                _NEXUS_CHANNEL,
                SessionEvent(
                    kind="settings_changed",
                    data={
                        "yolo_mode": updated.yolo_mode,
                        "yolo_scheduled": updated.yolo_scheduled,
                        "ui_mode": updated.ui_mode,
                    },
                ),
            )
        except Exception:
            pass

    return SettingsPayload(
        yolo_mode=updated.yolo_mode,
        yolo_scheduled=updated.yolo_scheduled,
        ui_mode=updated.ui_mode,
    )
