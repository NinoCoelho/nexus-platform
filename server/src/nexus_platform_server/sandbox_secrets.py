# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Credentials for the server sandbox.

A command gets ONLY the credentials the user is entitled to AND that it names
(``$NAME``, ``os.environ["NAME"]``…). ``NEXUS_PLATFORM_CRED_NAME``, the form the
worker env and the agent prompt use, works too: each variable is set under the
spelling the command used. The gateway resolves them itself: the
``env`` sent by the worker/model is still ignored. Values are masked in the output
(best effort: a command that re-encodes a value gets past the mask).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from .spawn_env import entitled_credential_values

log = logging.getLogger(__name__)

_PREFIX = "NEXUS_PLATFORM_CRED_"
# a shorter "secret" would mask ordinary words all over the output
_MIN_MASKED = 6


def referenced_secrets(config: Any, store: Any, user_id: str, command: str) -> dict[str, str]:
    try:
        entitled = entitled_credential_values(config, store, user_id)
    except Exception:
        log.exception("sandbox: could not load credentials (user %s)", user_id)
        return {}
    out: dict[str, str] = {}
    for env_name, value in entitled.items():
        name = env_name.removeprefix(_PREFIX)
        for spelling in (name, env_name):
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(spelling)}(?![A-Za-z0-9_])", command):
                out[spelling] = value
    return out


def mask(data: bytes, secrets: dict[str, str]) -> bytes:
    # longest first: one value may contain another
    for name, value in sorted(secrets.items(), key=lambda kv: -len(kv[1])):
        if len(value) >= _MIN_MASKED:
            data = data.replace(value.encode(), f"${name}".encode())
    return data


class StreamMask:
    """Masks chunked output: holds back a tail that may be the start of a value."""

    def __init__(self, secrets: dict[str, str], sink: Callable[[str, bytes], None]) -> None:
        self._secrets = secrets
        self._values = [v.encode() for v in secrets.values() if len(v) >= _MIN_MASKED]
        self._sink = sink
        self._held: dict[str, bytes] = {}

    def __call__(self, stream: str, data: bytes) -> None:
        buf = mask(self._held.get(stream, b"") + data, self._secrets)
        keep = 0
        for value in self._values:
            for size in range(min(len(value) - 1, len(buf)), keep, -1):
                if buf.endswith(value[:size]):
                    keep = size
                    break
        self._held[stream] = buf[len(buf) - keep:]
        if len(buf) > keep:
            self._sink(stream, buf[:len(buf) - keep])

    def flush(self) -> None:
        for stream, rest in self._held.items():
            if rest:
                self._sink(stream, rest)
        self._held = {}
