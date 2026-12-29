# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Push-sending adapter (APNs): alerts and Live Activity updates.

Disabled (`NullPushSender`) unless `[push.apns]` in `platform.toml` names a .p8
key, its key id, the team id and the app's bundle id. The key stays on this
machine; payloads never carry chat content.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx
import jwt

log = logging.getLogger(__name__)

_HOSTS = {
    "production": "https://api.push.apple.com",
    "sandbox": "https://api.sandbox.push.apple.com",
}
# APNs refuses a provider token older than 1h, and throttles one renewed too often.
_TOKEN_TTL_S = 40 * 60
_DEAD_REASONS = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic", "ExpiredToken"}


@dataclass(frozen=True)
class ApnsConfig:
    key_path: str = ""
    key_id: str = ""
    team_id: str = ""
    bundle_id: str = "br.com.opex.nexus-platform"

    @classmethod
    def from_toml(cls, raw: dict[str, Any]) -> ApnsConfig:
        push = raw.get("push")
        apns = push.get("apns") if isinstance(push, dict) else None
        if not isinstance(apns, dict):
            return cls()
        return cls(**{
            k: str(apns[k]).strip() for k in ("key_path", "key_id", "team_id", "bundle_id")
            if apns.get(k)
        })

    @property
    def complete(self) -> bool:
        return bool(self.key_path and self.key_id and self.team_id and self.bundle_id)


class PushSender(Protocol):
    enabled: bool

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None,
                   alert: dict[str, Any] | None = None) -> int:
        """Delivers the notification; returns how many destinations accepted."""
        ...

    async def send_activity(self, token: str, environment: str, *, aps: dict[str, Any],
                            priority: int) -> bool:
        """One Live Activity update/end."""
        ...


class NullPushSender:
    """Default: sends nothing (no APNs key configured)."""

    enabled = False

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None,
                   alert: dict[str, Any] | None = None) -> int:
        return 0

    async def send_activity(self, token: str, environment: str, *, aps: dict[str, Any],
                            priority: int) -> bool:
        return False


class ApnsSender:
    """Token-based (.p8, ES256) APNs over HTTP/2."""

    enabled = True

    def __init__(
        self,
        config: ApnsConfig,
        private_key: str,
        *,
        on_dead_token: Callable[[str], None] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self._key = private_key
        self._on_dead = on_dead_token
        self._client = client
        self._jwt = ("", 0.0)

    def _provider_token(self) -> str:
        token, issued = self._jwt
        now = time.time()
        if not token or now - issued > _TOKEN_TTL_S:
            token = jwt.encode(
                {"iss": self.config.team_id, "iat": int(now)}, self._key,
                algorithm="ES256", headers={"kid": self.config.key_id},
            )
            self._jwt = (token, now)
        return token

    async def _post(self, token: str, environment: str, payload: dict[str, Any],
                    *, push_type: str, topic: str, priority: int) -> bool:
        if self._client is None:
            self._client = httpx.AsyncClient(http2=True, timeout=10.0)
        host = _HOSTS.get(environment, _HOSTS["production"])
        try:
            resp = await self._client.post(
                f"{host}/3/device/{token}",
                content=json.dumps(payload, separators=(",", ":")),
                headers={
                    "authorization": f"bearer {self._provider_token()}",
                    "apns-push-type": push_type,
                    "apns-topic": topic,
                    "apns-priority": str(priority),
                },
            )
        except (httpx.HTTPError, ValueError, jwt.PyJWTError) as exc:
            log.warning("apns: send failed (%s)", type(exc).__name__)
            return False
        if resp.status_code == 200:
            return True
        try:
            reason = str(resp.json().get("reason", ""))
        except ValueError:
            reason = ""
        if resp.status_code == 410 or reason in _DEAD_REASONS:
            if self._on_dead is not None:
                self._on_dead(token)
        else:
            log.warning("apns: refused (HTTP %s %s)", resp.status_code, reason)
        return False

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None,
                   alert: dict[str, Any] | None = None) -> int:
        """``alert`` (e.g. localisation keys) replaces title/body when given."""
        sent = 0
        for row in tokens:
            aps = {"alert": alert or {"title": title, "body": body}, "sound": "default"}
            extra = dict(data or {})
            if row.get("server_ref"):
                extra["server_ref"] = row["server_ref"]
            sent += await self._post(
                row["token"], row.get("environment", "production"), {**extra, "aps": aps},
                push_type="alert", topic=self.config.bundle_id, priority=10,
            )
        return sent

    async def send_activity(self, token: str, environment: str, *, aps: dict[str, Any],
                            priority: int) -> bool:
        return await self._post(
            token, environment, {"aps": aps}, push_type="liveactivity",
            topic=f"{self.config.bundle_id}.push-type.liveactivity", priority=priority,
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


def build_sender(config: ApnsConfig, *, on_dead_token: Callable[[str], None]) -> PushSender:
    if not config.complete:
        return NullPushSender()
    try:
        key = Path(config.key_path).expanduser().read_text(encoding="utf-8")
    except OSError:
        log.warning("apns: cannot read the key file named in [push.apns]; push is off")
        return NullPushSender()
    return ApnsSender(config, key, on_dead_token=on_dead_token)
