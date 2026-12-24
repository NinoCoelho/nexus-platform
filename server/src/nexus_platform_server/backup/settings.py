# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``<home>/backup.toml`` (0600): instance identity, keys and destinations."""

from __future__ import annotations

import os
import secrets
import socket
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import tomli_w

from .errors import BackupError

FILE_NAME = "backup.toml"


@dataclass
class BackupSettings:
    instance_id: str = ""
    instance_name: str = ""
    # public halves and the signing key; the age identity is never stored here
    age_recipient: str = ""
    signing_key: str = ""
    kit_created_at: str = ""
    include_models: bool = False
    destinations: list[dict[str, Any]] = field(default_factory=list)
    # see schedule.py; retention rules live in each destination under "retention"
    schedule: dict[str, Any] = field(default_factory=dict)

    def destination(self, dest_id: str | None) -> dict[str, Any] | None:
        if dest_id is None:
            return self.destinations[0] if self.destinations else None
        return next((d for d in self.destinations if d.get("id") == dest_id), None)


def check_local_path(home: Path, path: Path) -> None:
    """A backup folder inside the data would be left out of backups and block restores."""
    home, path = home.resolve(), path.expanduser().resolve()
    if home.is_relative_to(path) or (
        path.is_relative_to(home) and not path.is_relative_to(home / "backups")
    ):
        raise BackupError(f"choose a folder outside {home} (or {home / 'backups'})")


def load(home: Path) -> BackupSettings:
    path = home / FILE_NAME
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    known = {k: v for k, v in raw.items() if k in BackupSettings.__dataclass_fields__}
    cfg = BackupSettings(**known)
    if not cfg.instance_id:
        cfg.instance_id = secrets.token_hex(8)
        cfg.instance_name = cfg.instance_name or socket.gethostname().split(".")[0]
    return cfg


def save(home: Path, cfg: BackupSettings) -> None:
    home.mkdir(parents=True, exist_ok=True)
    tmp = home / (FILE_NAME + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        tomli_w.dump(asdict(cfg), fh)
    os.replace(tmp, home / FILE_NAME)
