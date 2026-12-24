# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Restore in two steps: :func:`stage` (validate, touches nothing) and :func:`apply`.

``apply`` must run with the gateway stopped (or at boot, before any database is opened).
The current content is moved to ``<home>/.pre-restore-<ts>``, never deleted, and moved back
if anything fails.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import fcntl
import json
import os
import re
import shutil
import sqlite3
import tomllib
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

from ..security import fernet_for
from . import archive, engine, inventory, metadata, settings, version
from .destinations import Destination
from .errors import BackupError

_WORK = ".restore"
_TEXT_CONFIGS = (
    "platform.toml",
    "config.toml",
    "secrets.env",
    "users/*/.nexus-platform/config.toml",
    "users/*/.nexus-platform/settings.json",
    "users/*/.nexus-platform/folder_graphs.json",
)


@contextlib.contextmanager
def gateway_lock(home: Path, exclusive: bool) -> Iterator[None]:
    """The gateway holds this shared for its lifetime; a restore needs it exclusively."""
    run = home / "run"
    run.mkdir(parents=True, exist_ok=True)
    mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    with (run / "gateway.lock").open("a") as fh:
        try:
            fcntl.flock(fh, mode | fcntl.LOCK_NB)
        except OSError as exc:
            raise BackupError("the gateway is running on this home: stop it first") from exc
        yield


def stage(
    home: Path, dest: Destination, meta: dict[str, Any], kit: metadata.RecoveryKit
) -> dict[str, Any]:
    """Downloads, authenticates and unpacks a backup under ``<home>/.restore``."""
    home = home.resolve()
    engine.check_signature(meta, kit)
    if version.is_newer_than_installed(meta.get("code") or {}):
        code = meta.get("code") or {}
        raise BackupError(
            f"this backup needs newer code ({code.get('tag') or code.get('commit')}): "
            "update the installation first"
        )
    if meta.get("format", 0) > metadata.FORMAT_VERSION:
        raise BackupError("unknown backup format: update the installation first")
    work = home / _WORK
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, mode=0o700)
    try:
        # the download plus the unpacked (compressed about 2:1 or better) content
        needed = int(meta.get("size", 0)) * 3
        if shutil.disk_usage(work).free < needed:
            raise BackupError(f"not enough disk space: about {needed >> 20} MB needed")
        local = work / "backup.age"
        dest.fetch(meta["key"] + engine.ARCHIVE_SUFFIX, local)
        if archive.sha256_file(local) != meta.get("sha256"):
            raise BackupError("checksum mismatch: the archive does not match its metadata")
        content = work / "content"
        manifest = archive.extract(local, kit.identity, content)
        local.unlink()
        _build_tree(content / "home", manifest)
        manifest["warnings"] = list(manifest.get("warnings") or [])
        manifest["warnings"] += archive.database_problems(content / "home")
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    plan = {"meta": meta, "manifest": {k: v for k, v in manifest.items() if k != "files"}}
    (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return plan


def _build_tree(root: Path, manifest: dict[str, Any]) -> None:
    """Directories, then symlinks (last, so nothing is ever written through one)."""
    root.mkdir(parents=True, exist_ok=True)
    links = manifest.get("symlinks") or {}
    for rel in manifest.get("dirs") or []:
        _inside(root, rel).mkdir(parents=True, exist_ok=True)
    for rel, target in links.items():
        path = _inside(root, rel)
        if any(rel.startswith(other + "/") for other in links):
            raise BackupError(f"unsafe link in archive: {rel}")
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)


def _inside(root: Path, rel: str) -> Path:
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts:
        raise BackupError(f"unsafe path in archive: {rel}")
    return root.joinpath(*parts)


class _Moves:
    """Renames recorded on disk before they happen, so a crash can be undone."""

    def __init__(self, journal: Path) -> None:
        self.journal = journal
        self.done: list[list[str]] = (
            json.loads(journal.read_text(encoding="utf-8")) if journal.exists() else []
        )

    def move(self, source: Path, target: Path) -> None:
        self.done.append([str(source), str(target)])
        tmp = self.journal.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.done), encoding="utf-8")
        os.replace(tmp, self.journal)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(source, target)

    def undo(self) -> None:
        for source, target in reversed(self.done):
            src, dst = Path(source), Path(target)
            if (dst.exists() or dst.is_symlink()) and not (src.exists() or src.is_symlink()):
                src.parent.mkdir(parents=True, exist_ok=True)
                os.rename(dst, src)
        self.done = []
        self.journal.unlink(missing_ok=True)


def apply(home: Path, revoke_sessions: bool = False, keep: tuple[Path, ...] = ()) -> dict[str, Any]:
    """Swaps the staged content in. Returns a report; on any failure rolls back and raises."""
    home = home.resolve()
    work = home / _WORK
    try:
        plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("nothing staged to restore") from exc
    manifest, meta = plan["manifest"], plan["meta"]
    moves = _Moves(work / "journal.json")
    moves.undo()  # leftovers of an interrupted attempt
    previous = home / f".pre-restore-{_dt.datetime.now(_dt.UTC):%Y%m%dT%H%M%SZ}"
    staged = work / "content" / "home"
    kept = {p.resolve() for p in keep}
    patterns = inventory.exclusions(bool(manifest.get("include_models")))
    # this host's own backup keys, destinations and history win over the backup's copy
    preserved: tuple[str, ...] = ()
    if settings.load(home).age_recipient:
        preserved = (settings.FILE_NAME, "backup-state.json", "backup-audit.jsonl")
    for path in kept:
        settings.check_local_path(home, path)
    try:
        previous.mkdir(mode=0o700)
        for item in sorted(home.iterdir()):
            if item == previous or item.name == _WORK or item.name.startswith(".pre-restore-"):
                continue
            if item.name in preserved:
                continue
            if any(k == item or k.is_relative_to(item) for k in kept):
                continue
            # caches and runtime state the backup does not carry stay where they are
            if inventory.is_excluded(item.name, patterns) and not (staged / item.name).exists():
                continue
            moves.move(item, previous / item.name)
        for item in sorted(staged.iterdir()):
            target = home / item.name
            if item.name in preserved or item.name == "run":
                continue
            if target.exists() or target.is_symlink():
                raise BackupError(f"{item.name} appeared during the restore: is something running?")
            moves.move(item, target)
        for pattern in patterns:
            if "/" not in pattern:
                continue
            for cache in previous.glob(pattern):
                target = home / cache.relative_to(previous)
                if not target.exists() and target.parent.is_dir():
                    moves.move(cache, target)
        report = _relocate(home, manifest, work / "content")
        if revoke_sessions:
            _revoke_sessions(home)
        report["warnings"] = list(manifest.get("warnings") or []) + doctor(home)
    except BaseException:
        moves.undo()
        raise
    report.update(
        backup_id=meta.get("backup_id"),
        restored_at=_dt.datetime.now(_dt.UTC).isoformat(timespec="seconds"),
        previous=str(previous),
    )
    shutil.rmtree(work, ignore_errors=True)
    return report


def _relocate(home: Path, manifest: dict[str, Any], content: Path) -> dict[str, Any]:
    """Rewrites the old home prefix in databases, configs and links; places external files."""
    instance_paths = [manifest.get("home", "")]
    instance_paths.append((manifest.get("instance") or {}).get("home_as_configured", ""))
    old_homes = [p for p in dict.fromkeys(instance_paths) if p and p != str(home)]
    replacements = [(old, str(home)) for old in old_homes]
    for name, original in (manifest.get("external") or {}).items():
        source = _inside(content, name)
        if source.is_file() and not Path(original).exists():
            target = home / "external" / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            replacements.insert(0, (original, str(target)))

    changed = 0
    for old, new in replacements:
        for db_name in ("platform.db", "knowledge.db"):
            changed += _rewrite_database(home / db_name, old, new)
        changed += _rewrite_texts(home, old, new)
        changed += _rewrite_links(home, old, new)
    _pin_user_homes(home)
    return {"rewritten": changed, "old_home": manifest.get("home"), "home": str(home)}


def _rewrite_database(path: Path, old: str, new: str) -> int:
    if not path.exists():
        return 0
    changed = 0
    with closing(sqlite3.connect(path)) as db:
        tables = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'"
        ).fetchall()
        for (table,) in tables:
            for column in db.execute(f'PRAGMA table_info("{table}")').fetchall():
                col = f'"{column[1]}"'
                try:
                    cursor = db.execute(
                        f'UPDATE "{table}" SET {col} = ? || substr({col}, ?) '
                        f"WHERE typeof({col}) = 'text' AND ({col} = ? OR substr({col}, 1, ?) = ?)",
                        (new, len(old) + 1, old, len(old) + 1, old + "/"),
                    )
                    changed += max(cursor.rowcount, 0)
                except sqlite3.DatabaseError:
                    continue  # append-only audit tables and FTS shadow tables stay as they are
        db.commit()
    return changed


def _rewrite_texts(home: Path, old: str, new: str) -> int:
    pattern = re.compile(re.escape(old) + r"(?=[/\"'\s:]|$)", re.MULTILINE)
    changed = 0
    for glob in _TEXT_CONFIGS:
        for path in home.glob(glob):
            if path.is_symlink():
                continue
            text = path.read_text(encoding="utf-8", errors="surrogateescape")
            updated, count = pattern.subn(lambda _m: new, text)
            if count:
                path.write_text(updated, encoding="utf-8", errors="surrogateescape")
                changed += count
    return changed


def _rewrite_links(home: Path, old: str, new: str) -> int:
    changed = 0
    for root, dirs, files in os.walk(home):
        dirs[:] = [d for d in dirs if d != _WORK and not d.startswith(".pre-restore-")]
        for name in dirs + files:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                continue
            target = os.readlink(path)
            if target == old or target.startswith(old + "/"):
                os.unlink(path)
                os.symlink(new + target[len(old) :], path)
                changed += 1
    return changed


def _pin_user_homes(home: Path) -> None:
    """``users.home_path`` always lives under this home (the gateway requires it)."""
    db_path = home / "platform.db"
    if not db_path.exists():
        return
    with closing(sqlite3.connect(db_path)) as db:
        for user_id, current in db.execute("SELECT id, home_path FROM users").fetchall():
            wanted = home / "users" / str(user_id)
            if str(current) != str(wanted) and wanted.is_dir():
                db.execute("UPDATE users SET home_path = ? WHERE id = ?", (str(wanted), user_id))
        db.commit()


def _revoke_sessions(home: Path) -> None:
    now = _dt.datetime.now(_dt.UTC).isoformat()
    with closing(sqlite3.connect(home / "platform.db")) as db:
        db.execute("UPDATE auth_sessions SET revoked_at = ? WHERE revoked_at IS NULL", (now,))
        db.commit()


def doctor(home: Path) -> list[str]:
    """Post-restore checks. Raises on what would leave the instance unusable."""
    warnings: list[str] = []
    db_path, secret_path = home / "platform.db", home / "jwt_secret"
    if not db_path.is_file() or not secret_path.is_file():
        raise BackupError("platform.db or jwt_secret missing after restore")
    cipher = fernet_for(secret_path.read_text(encoding="utf-8").strip())
    with closing(sqlite3.connect(db_path)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise BackupError("platform.db is corrupt")
        for user_id, path in db.execute("SELECT id, home_path FROM users").fetchall():
            if not Path(path).is_dir():
                raise BackupError(f"home of user {user_id} is missing: {path}")
        readable = unreadable = 0
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for column in db.execute(f'PRAGMA table_info("{table}")').fetchall():
                if not column[1].endswith("_enc"):
                    continue
                query = f'SELECT "{column[1]}" FROM "{table}" WHERE "{column[1]}" != \'\''
                for (value,) in db.execute(query).fetchall():
                    try:
                        cipher.decrypt(str(value).encode())
                        readable += 1
                    except Exception:  # noqa: BLE001 — any failure means unreadable
                        unreadable += 1
        if unreadable and not readable:
            raise BackupError("jwt_secret does not open the stored credentials")
        if unreadable:
            warnings.append(f"{unreadable} stored credential(s) cannot be decrypted")
        warnings += _missing_env(home, db)
    return warnings


def _missing_env(home: Path, db: sqlite3.Connection) -> list[str]:
    names: set[str] = set()
    for table in ("providers", "models"):
        with contextlib.suppress(sqlite3.DatabaseError):
            query = f"SELECT api_key_env FROM {table} WHERE api_key_env != ''"
            names.update(str(row[0]) for row in db.execute(query).fetchall())
    with contextlib.suppress(OSError, ValueError):
        raw = tomllib.loads((home / "platform.toml").read_text(encoding="utf-8"))
        names.update(m["api_key_env"] for m in raw.get("models", []) if m.get("api_key_env"))
    declared = set()
    with contextlib.suppress(OSError):
        for line in (home / "secrets.env").read_text(encoding="utf-8").splitlines():
            declared.add(line.removeprefix("export ").split("=", 1)[0].strip())
    return [
        f"environment variable {name} is not set on this host (see host/env.json in the backup)"
        for name in sorted(names - declared - set(os.environ))
    ]
