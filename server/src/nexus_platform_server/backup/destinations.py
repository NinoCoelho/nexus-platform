# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Where backups are stored. Keys are ``<instance_id>/<backup_id><suffix>``."""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .archive import sha256_file
from .errors import BackupError


class Destination(ABC):
    @abstractmethod
    def put(self, source: Path, key: str) -> None: ...

    @abstractmethod
    def fetch(self, key: str, target: Path) -> None: ...

    @abstractmethod
    def list(self) -> dict[str, int]:
        """Every object under the destination: ``{key: size}``."""

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @abstractmethod
    def read(self, key: str) -> bytes:
        """Small objects only (metadata sidecars)."""

    @abstractmethod
    def sha256(self, key: str) -> str: ...

    def test(self) -> None:
        """Writes, reads back and deletes a probe object."""
        key = f".probe/{uuid.uuid4().hex}"
        probe = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        probe.write_bytes(b"nexus")
        try:
            self.put(probe, key)
            if self.read(key) != b"nexus":
                raise BackupError("destination returned different content")
            self.delete(key)
        finally:
            probe.unlink(missing_ok=True)


class LocalDestination(Destination):
    def __init__(self, path: str) -> None:
        if not path:
            raise BackupError("local destination needs a path")
        self.root = Path(path).expanduser().resolve()

    def _path(self, key: str) -> Path:
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root):
            raise BackupError(f"invalid key: {key}")
        return target

    def put(self, source: Path, key: str) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        partial = target.with_name(target.name + ".partial")
        try:
            shutil.copyfile(source, partial)
            partial.chmod(0o600)
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)

    def fetch(self, key: str, target: Path) -> None:
        shutil.copyfile(self._path(key), target)

    def list(self) -> dict[str, int]:
        if not self.root.is_dir():
            return {}
        return {
            p.relative_to(self.root).as_posix(): p.stat().st_size
            for p in self.root.glob("*/*")
            if p.is_file() and not p.name.endswith(".partial")
        }

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def sha256(self, key: str) -> str:
        return sha256_file(self._path(key))


def open_destination(spec: dict[str, Any]) -> Destination:
    if spec.get("type") == "local":
        return LocalDestination(str(spec.get("path", "")))
    from . import remote

    if spec.get("type") == "s3":
        return remote.S3Destination(spec)
    if spec.get("type") == "sftp":
        return remote.SftpDestination(spec)
    raise BackupError(f"unsupported destination type: {spec.get('type')!r}")
