# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Push-sending adapter (APNs) — interface + DISABLED implementation.

The gateway only stores tokens (routes_devices.py). Actually sending requires a
.p8 key / team id / key id from the operator's Apple account; none of that exists
in the repository. `NullPushSender` is the default: `enabled == False`, `send`
does nothing. A real adapter (HTTP/2 to api.push.apple.com with JWT ES256)
implements `PushSender` and is plugged into `app.state.platform.push_sender`.
"""

from __future__ import annotations

from typing import Any, Protocol


class PushSender(Protocol):
    enabled: bool

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None) -> int:
        """Delivers the notification; returns how many destinations accepted."""
        ...


class NullPushSender:
    """Default: sends nothing (no APNs certificates/keys)."""

    enabled = False

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None) -> int:
        return 0
