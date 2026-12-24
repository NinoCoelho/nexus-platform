# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Recovery kit and the signed, plaintext ``.meta.json`` sidecar of each backup."""

from __future__ import annotations

import base64
import datetime as _dt
import json
from dataclasses import dataclass
from typing import Any

import pyrage
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .errors import BackupError

FORMAT_VERSION = 1
_PUB_PREFIX = "# nexus-signing-public:"


@dataclass(frozen=True)
class RecoveryKit:
    identity: str  # AGE-SECRET-KEY-...
    signing_public: str

    def render(self, instance_name: str, instance_id: str) -> str:
        """An age identity file (``age -d -i kit.txt``) that also pins the signer."""
        now = _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")
        return (
            "# Nexus recovery kit. Keep it OFF the server: without it no backup can be restored.\n"
            f"# instance: {instance_name} ({instance_id})\n"
            f"# created: {now}\n"
            f"{_PUB_PREFIX} {self.signing_public}\n"
            f"{self.identity}\n"
        )

    @classmethod
    def parse(cls, text: str) -> "RecoveryKit":
        identity = public = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith(_PUB_PREFIX):
                public = line[len(_PUB_PREFIX) :].strip()
            elif line.startswith("AGE-SECRET-KEY-"):
                identity = line
        if not identity or not public:
            raise BackupError("not a Nexus recovery kit")
        return cls(identity=identity, signing_public=public)


def generate_keys() -> tuple[RecoveryKit, str, str]:
    """``(kit, age_recipient, signing_private)``; only the last two stay on the server."""
    identity = pyrage.x25519.Identity.generate()
    signer = Ed25519PrivateKey.generate()
    private = base64.b64encode(signer.private_bytes_raw()).decode()
    public = base64.b64encode(signer.public_key().public_bytes_raw()).decode()
    return RecoveryKit(str(identity), public), str(identity.to_public()), private


def _canonical(meta: dict[str, Any]) -> bytes:
    body = {k: v for k, v in meta.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign(meta: dict[str, Any], signing_private: str) -> dict[str, Any]:
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(signing_private))
    return {**meta, "signature": base64.b64encode(key.sign(_canonical(meta))).decode()}


def signature_ok(meta: dict[str, Any], signing_public: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(signing_public))
        key.verify(base64.b64decode(meta.get("signature", "")), _canonical(meta))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True
