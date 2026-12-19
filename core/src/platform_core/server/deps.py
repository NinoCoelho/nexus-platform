# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""FastAPI dependency getters for shared app state.

All route modules import their dependencies from here so that
handler functions never reference ``app.py`` directly (avoids circular imports).
Each getter reads from ``request.app.state`` which ``create_app()`` populates.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Request

if TYPE_CHECKING:
    from ..agent.loop import Agent
    from ..skills.registry import SkillRegistry
    from .session_store import SessionStore
    from .settings import SettingsStore


def get_agent(request: Request) -> "Agent":
    return request.app.state.agent


def get_sessions(request: Request) -> "SessionStore":
    return request.app.state.sessions


def get_settings_store(request: Request) -> "SettingsStore":
    return request.app.state.settings_store


def get_registry(request: Request) -> "SkillRegistry":
    return request.app.state.registry


def get_app_state(request: Request) -> dict[str, Any]:
    """Return the mutable cfg+prov_reg dict (by reference)."""
    return request.app.state.mutable_state


def get_graphrag_cfg(request: Request) -> Any:
    return request.app.state.graphrag_cfg


def get_job_tracker(request: Request) -> Any:
    return request.app.state.job_tracker


def get_locale(request: Request) -> str:
    """Resolve the request's preferred language.

    Order: ``X-Nexus-Lang`` (account language from the gateway) → ``X-Locale``
    request header → last account language seen by this worker →
    ``cfg.ui.language`` → ``"en"``. Coerced to a supported language so a stray
    header value can't propagate further.
    """
    from ..i18n import effective_language, from_account, normalize

    acct = from_account(request.headers.get("x-nexus-lang"))
    if acct:
        return acct
    header = request.headers.get("x-locale")
    if header:
        return normalize(header)
    cfg = request.app.state.mutable_state.get("cfg") if hasattr(request.app.state, "mutable_state") else None
    return effective_language(getattr(getattr(cfg, "ui", None), "language", None))

