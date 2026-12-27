# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``/auth/local/*`` — only in the standalone Mac app (registered by ``create_app``).

The app proves itself with the secret it generated for this launch and handed over on the
gateway's stdin. Pages and other local processes never see it, so nobody else on this Mac can
open a session.
"""

from __future__ import annotations

import datetime as _dt
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Request

from .errors import ApiProblem
from .security import sha256_hex
from .standalone import SESSION_AGENT, local_user
from .supervisor import secrets_eq

PAIR_TTL_MIN = 2
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _app_only(request: Request) -> None:
    expected = request.app.state.platform.local_secret
    given = request.headers.get("x-nexus-local-secret", "")
    if not expected or not given or not secrets_eq(expected, given):
        raise ApiProblem(403, "forbidden", code="forbidden")


router = APIRouter(prefix="/auth/local", dependencies=[Depends(_app_only)])


@router.post("/session")
def open_session(request: Request) -> dict[str, Any]:
    """New web session for the local user; replaces the one of the previous launch."""
    platform = request.app.state.platform
    user = local_user(platform.store)
    for session in platform.store.list_sessions(user["id"]):
        if session["user_agent"] == SESSION_AGENT and not session["revoked_at"]:
            platform.store.revoke_session(session["id"])
    return platform.auth.issue_session(user, SESSION_AGENT)


@router.post("/pair-code")
def pair_code(request: Request) -> dict[str, str]:
    """Single-use code the app exchanges at ``POST /satellite/pair``, like any satellite."""
    platform = request.app.state.platform
    platform.store.prune_pairing_codes()
    code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    expires = _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=PAIR_TTL_MIN)
    platform.store.create_pairing_code(
        sha256_hex(code), local_user(platform.store)["id"], "satellite", expires.isoformat(),
        make_default=True,
    )
    return {"code": f"{code[:4]}-{code[4:]}"}
