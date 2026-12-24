# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Create, list and verify backups on a destination."""

from __future__ import annotations

import contextlib
import datetime as _dt
import fcntl
import json
import platform
import secrets
import shutil
import socket
import sqlite3
import tempfile
import threading
import tomllib
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

from . import archive, metadata, settings, version
from .destinations import Destination
from .errors import BackupError

ARCHIVE_SUFFIX = ".tar.gz.age"
META_SUFFIX = ".meta.json"
PIN_SUFFIX = ".pin"  # never removed by retention
BAD_SUFFIX = ".bad"  # failed a later verification
_LISTING_FIELDS = ("key", "size_on_destination", "pinned", "corrupt")


_held = threading.local()


@contextlib.contextmanager
def job_lock(home: Path, wait: bool = False) -> Iterator[None]:
    """One backup/restore job at a time per home (CLI, scheduler and Admin share it)."""
    held: set[str] = _held.__dict__.setdefault("homes", set())
    name = str(home.resolve())
    if name in held:
        yield
        return
    run = home / "run"
    run.mkdir(parents=True, exist_ok=True)
    with (run / "backup.lock").open("w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError as exc:
            raise BackupError("another backup or restore is already running") from exc
        held.add(name)
        try:
            yield
        finally:
            held.discard(name)


def _public_url(home: Path) -> str:
    try:
        raw = tomllib.loads((home / "platform.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str((raw.get("server") or {}).get("public_url") or "")


def _user_count(home: Path) -> int:
    db_path = home / "platform.db"
    if not db_path.exists():
        return 0
    try:
        with closing(sqlite3.connect(db_path, timeout=10)) as db:
            return int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    except sqlite3.Error:
        return 0


def require_keys(cfg: settings.BackupSettings) -> None:
    if not cfg.age_recipient or not cfg.signing_key:
        raise BackupError("no recovery key yet: run `nexus-platform-backup init`")


def create_backup(
    home: Path,
    dest: Destination | dict[str, Destination],
    actor: str,
    trigger: str = "manual",
    include_models: bool | None = None,
    skip: tuple[Path, ...] = (),
    progress: archive.Progress | None = None,
    before_upload: Callable[[str, Destination, int], None] | None = None,
) -> dict[str, Any]:
    configured_home = str(home.absolute())
    home = home.resolve()
    if not (home / "platform.db").exists():
        raise BackupError(f"not a platform home: {home}")
    cfg = settings.load(home)
    require_keys(cfg)
    models = cfg.include_models if include_models is None else include_models
    now = _dt.datetime.now(_dt.UTC)
    backup_id = f"{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    header = {
        "format": metadata.FORMAT_VERSION,
        "backup_id": backup_id,
        "created_at": now.isoformat(timespec="seconds"),
        "instance": {
            "id": cfg.instance_id,
            "name": cfg.instance_name,
            "public_url": _public_url(home),
            "hostname": socket.gethostname(),
            "os": platform.system(),
            "home": str(home),
            "home_as_configured": configured_home,
        },
        "code": version.current(),
    }
    key = f"{cfg.instance_id}/{backup_id}"
    work_root = home / "run"
    work_root.mkdir(parents=True, exist_ok=True)
    with job_lock(home), tempfile.TemporaryDirectory(dir=work_root) as work:
        local = Path(work) / (backup_id + ARCHIVE_SUFFIX)
        manifest = archive.create(
            home, local, cfg.age_recipient, header, models, skip=skip, progress=progress
        )
        size, digest = local.stat().st_size, archive.sha256_file(local)
        meta = metadata.sign(
            {
                **header,
                "created_by": actor,
                "trigger": trigger,
                "size": size,
                "sha256": digest,
                "counts": {"users": _user_count(home), "files": len(manifest["files"])},
                "include_models": models,
                "warnings": manifest["warnings"],
            },
            cfg.signing_key,
        )
        sidecar = Path(work) / (backup_id + META_SUFFIX)
        sidecar.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        targets = dest if isinstance(dest, dict) else {"destination": dest}
        failed: dict[str, str] = {}
        for name, target in targets.items():
            if progress:
                progress(f"uploading to {name}", size)
            try:
                if before_upload:
                    before_upload(name, target, size)
                _upload(target, key, local, sidecar, size, digest)
            except (BackupError, OSError) as exc:
                failed[name] = str(exc)
    if len(failed) == len(targets):
        raise BackupError("; ".join(f"{n}: {e}" for n, e in failed.items()))
    return {**meta, "failed_destinations": failed}


def _upload(
    dest: Destination, key: str, local: Path, sidecar: Path, size: int, digest: str
) -> None:
    dest.put(local, key + ARCHIVE_SUFFIX)
    if dest.list().get(key + ARCHIVE_SUFFIX) != size or dest.sha256(key + ARCHIVE_SUFFIX) != digest:
        dest.delete(key + ARCHIVE_SUFFIX)
        raise BackupError("upload verification failed, the remote copy was removed")
    # the sidecar goes last: an archive without one is an incomplete upload
    dest.put(sidecar, key + META_SUFFIX)


def list_backups(dest: Destination) -> list[dict[str, Any]]:
    """Every complete backup on the destination (any instance), newest first."""
    objects = dest.list()
    found = []
    for key in objects:
        if not key.endswith(META_SUFFIX):
            continue
        base = key[: -len(META_SUFFIX)]
        if base + ARCHIVE_SUFFIX not in objects:
            continue
        try:
            meta = json.loads(dest.read(key))
            if not isinstance(meta.get("instance"), dict) or not meta.get("created_at"):
                continue
        except (ValueError, OSError, AttributeError):
            continue
        meta["key"] = base
        meta["pinned"] = base + PIN_SUFFIX in objects
        meta["corrupt"] = base + BAD_SUFFIX in objects
        meta["size_on_destination"] = objects[base + ARCHIVE_SUFFIX]
        found.append(meta)
    return sorted(found, key=lambda m: str(m["created_at"]), reverse=True)


def find_backup(dest: Destination, backup_id: str) -> dict[str, Any]:
    for meta in list_backups(dest):
        if meta.get("backup_id") == backup_id:
            return meta
    raise BackupError(f"backup not found: {backup_id}")


def verify_remote(dest: Destination, meta: dict[str, Any]) -> None:
    """Without the kit: the stored object still matches what was uploaded."""
    if dest.sha256(meta["key"] + ARCHIVE_SUFFIX) != meta.get("sha256"):
        set_marker(dest, meta["key"], BAD_SUFFIX, True)
        raise BackupError("checksum mismatch: the stored archive is corrupt or was replaced")


def set_marker(dest: Destination, key: str, suffix: str, on: bool) -> None:
    if not on:
        dest.delete(key + suffix)
        return
    with tempfile.TemporaryDirectory() as tmp:
        marker = Path(tmp) / "marker"
        marker.write_text("1")
        dest.put(marker, key + suffix)


def check_signature(meta: dict[str, Any], kit: metadata.RecoveryKit) -> None:
    body = {k: v for k, v in meta.items() if k not in _LISTING_FIELDS}
    if not metadata.signature_ok(body, kit.signing_public):
        raise BackupError("invalid signature: this backup was not made with this kit's instance")


def verify_full(dest: Destination, meta: dict[str, Any], kit: metadata.RecoveryKit) -> dict[str, Any]:
    """With the kit: signature, decryption, per-file hashes and database checks."""
    check_signature(meta, kit)
    with tempfile.TemporaryDirectory(prefix="nexus-verify-") as tmp:
        local = Path(tmp) / "backup.age"
        dest.fetch(meta["key"] + ARCHIVE_SUFFIX, local)
        if archive.sha256_file(local) != meta.get("sha256"):
            raise BackupError("checksum mismatch: the archive does not match its metadata")
        out = Path(tmp) / "content"
        manifest = archive.extract(local, kit.identity, out)
        local.unlink()
        # non-file entries are absent here: only the unpacked files are checked
        manifest["warnings"] = list(manifest.get("warnings") or [])
        manifest["warnings"] += archive.database_problems(out / "home")
        shutil.rmtree(out, ignore_errors=True)
    return manifest
