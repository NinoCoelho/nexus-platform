# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Signing of the commands the gateway sends to the satellite (Tier C).

What it proves (and what it does NOT prove):
- proves the `tool_call` came from whoever holds the gateway key, that nobody touched tool/args/timeout
  on the way (proxy, parked-ops DB), that it is for THIS device and THIS call, and that it is not
  replayed (nonce) nor old (exp);
- does NOT prove the user wanted that command — whoever decides that is still the owner, on their own
  device (confirmation, profile, policy). A compromised gateway has the key: C does not replace it.

Format (``sig`` inside the frame; Ed25519 over the text of ``signing_input``). ``args`` goes as the
canonical string that was signed: the satellite checks the signature over those bytes and then that
``parse(args) == frame.args`` — so it does not depend on two JSON canonicalizers agreeing.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

VERSION = "nexus-sig-v1"
KEY_FILE = "relay-signing.key"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def signing_input(
    *, kid: str, device_id: str, call_id: str, tool: str, timeout_ms: int, mutable: bool,
    iat: int, exp: int, nonce: str, args_c: str,
) -> bytes:
    return "\n".join(
        [
            VERSION, kid, device_id, call_id, tool, str(int(timeout_ms)),
            "1" if mutable else "0", str(iat), str(exp), nonce,
            hashlib.sha256(args_c.encode()).hexdigest(),
        ]
    ).encode()


class CommandSigner:
    def __init__(self, data_dir: Path) -> None:
        path = Path(data_dir) / KEY_FILE
        if path.exists():
            seed = path.read_bytes()
        else:
            seed = secrets.token_bytes(32)
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never readable by others
            with os.fdopen(fd, "wb") as f:
                f.write(seed)
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        raw = self._key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.public_key = _b64(raw)
        self.kid = hashlib.sha256(raw).hexdigest()[:16]

    def public_info(self) -> dict[str, str]:
        return {"alg": "ed25519", "kid": self.kid, "public_key": self.public_key}

    def sign(
        self, *, device_id: str, call_id: str, tool: str, args: dict[str, Any], timeout_ms: int,
        mutable: bool, ttl_s: int,
    ) -> dict[str, Any]:
        now = int(time.time())
        args_c = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        sig = {
            "v": 1, "kid": self.kid, "iat": now, "exp": now + int(ttl_s),
            "nonce": secrets.token_urlsafe(16), "args": args_c,
        }
        msg = signing_input(
            kid=self.kid, device_id=device_id, call_id=call_id, tool=tool, timeout_ms=timeout_ms,
            mutable=mutable, iat=sig["iat"], exp=sig["exp"], nonce=sig["nonce"], args_c=args_c,
        )
        sig["sig"] = _b64(self._key.sign(msg))
        return sig
