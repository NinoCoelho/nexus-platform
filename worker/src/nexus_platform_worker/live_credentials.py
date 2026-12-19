# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Live credentials: the gateway pushes the entitled set over UDS.

The worker is long-lived and the spawn env does not change by itself. The gateway calls
``PUT /internal/credentials`` when the user's entitled set changes; here we only
touch ``os.environ`` (memory-only — nothing goes to disk). ``secrets.resolve``
reads the env on each call, so ``$NAME`` resolves on the next use.
"""

from __future__ import annotations

import os
from typing import Any

from platform_core.secrets import PLATFORM_CRED_PREFIX


def apply_credentials(values: dict[str, str]) -> dict[str, int]:
    """Replaces the ``NEXUS_PLATFORM_CRED_*`` set with ``values``.

    Only touches keys with the prefix: sets/updates the received ones and removes those that
    did not arrive (live revocation). Any other variable is left intact.
    """
    wanted = {k: v for k, v in values.items() if k.startswith(PLATFORM_CRED_PREFIX) and isinstance(v, str)}
    removed = 0
    for key in [k for k in os.environ if k.startswith(PLATFORM_CRED_PREFIX) and k not in wanted]:
        del os.environ[key]
        removed += 1
    for key, val in wanted.items():
        os.environ[key] = val
    return {"set": len(wanted), "removed": removed}


def register(app: Any) -> None:
    """Registers ``PUT /internal/credentials`` on the worker app (UDS socket)."""
    from fastapi import Body

    async def put_credentials(payload: dict[str, Any] = Body(...)) -> dict[str, int]:
        values = payload.get("values")
        return apply_credentials(values if isinstance(values, dict) else {})

    app.add_api_route("/internal/credentials", put_credentials, methods=["PUT"], include_in_schema=False)
