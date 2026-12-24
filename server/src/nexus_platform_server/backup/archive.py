# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Streaming ``tar.gz`` + age encryption. Plaintext never touches the disk as an archive."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import IO, Any

import pyrage

from . import inventory
from .errors import BackupError

MANIFEST = "manifest.json"
_HOME = "home/"
_SQLITE_MAGIC = b"SQLite format 3\x00"
_SPOOL = 16 * 1024 * 1024
_SIDECARS = ("-wal", "-shm", "-journal")

Progress = Callable[[str, int], None]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def is_sqlite(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
    except OSError:
        return False


def _snapshot_sqlite(source: Path, work: Path) -> Path:
    """Consistent copy of a live database through SQLite's online backup API."""
    target = work / "snapshot.db"
    target.unlink(missing_ok=True)
    with closing(sqlite3.connect(source, timeout=30)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
    return target


class _TarWriter:
    def __init__(self, tar: tarfile.TarFile) -> None:
        self.tar = tar
        self.files: dict[str, str] = {}

    def add_stream(self, name: str, source: IO[bytes], mode: int, mtime: float) -> None:
        # spool first: the size in the header must match bytes read from a live file
        with tempfile.SpooledTemporaryFile(max_size=_SPOOL) as spool:
            digest = hashlib.sha256()
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                spool.write(chunk)
            info = tarfile.TarInfo(name)
            info.size = spool.tell()
            info.mode = mode
            info.mtime = int(mtime)
            spool.seek(0)
            self.tar.addfile(info, spool)
        self.files[name] = digest.hexdigest()

    def add_bytes(self, name: str, data: bytes) -> None:
        self.add_stream(name, io.BytesIO(data), 0o600, time.time())


def _write_tar(
    out: IO[bytes],
    home: Path,
    work: Path,
    header: dict[str, Any],
    include_models: bool,
    skip: tuple[Path, ...],
    progress: Progress | None,
) -> dict[str, Any]:
    warnings: list[str] = []
    dirs: list[str] = []
    links: dict[str, str] = {}
    external: dict[str, str] = {}
    # low compression level: most of the volume is already compressed, speed matters
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=4) as zipped:
        with tarfile.open(fileobj=zipped, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            writer = _TarWriter(tar)
            databases: set[str] = set()
            for entry in inventory.walk(home, include_models, skip, warnings):
                if entry.kind == "dir":
                    dirs.append(entry.rel)
                    continue
                if entry.kind == "symlink":
                    links[entry.rel] = os.readlink(entry.path)
                    continue
                if any(
                    entry.rel.endswith(s) and entry.rel[: -len(s)] in databases for s in _SIDECARS
                ):
                    continue
                try:
                    stat = entry.path.stat()
                    source = entry.path
                    if is_sqlite(entry.path):
                        try:
                            source = _snapshot_sqlite(entry.path, work)
                            databases.add(entry.rel)
                        except sqlite3.Error as exc:
                            warnings.append(f"raw copy of database {entry.rel}: {exc}")
                    with source.open("rb") as fh:
                        writer.add_stream(_HOME + entry.rel, fh, stat.st_mode & 0o777, stat.st_mtime)
                except FileNotFoundError:
                    continue  # deleted while the instance was running
                except PermissionError:
                    warnings.append(f"unreadable, not included: {entry.rel}")
                if progress and len(writer.files) % 200 == 0:
                    progress("archiving", len(writer.files))

            found = inventory.external_files(home)
            warnings += found.warnings
            for index, path in enumerate(found.files):
                name = f"external/{index}-{path.name}"
                try:
                    writer.add_bytes(name, path.read_bytes())
                except OSError:
                    warnings.append(f"unreadable, not included: {path}")
                    continue
                external[name] = str(path)
            for name, text in inventory.host_info().items():
                writer.add_bytes(f"host/{name}", text.encode())

            manifest = {
                **header,
                "home": str(home),
                "include_models": include_models,
                "files": writer.files,
                "dirs": dirs,
                "symlinks": links,
                "external": external,
                "warnings": warnings,
            }
            data = json.dumps(manifest).encode()  # ASCII: odd file names survive
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(data)
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(data))
    return manifest


def create(
    home: Path,
    out_path: Path,
    recipient: str,
    header: dict[str, Any],
    include_models: bool = False,
    skip: tuple[Path, ...] = (),
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Writes the encrypted archive to ``out_path`` and returns its manifest."""
    target = pyrage.x25519.Recipient.from_str(recipient)
    result: dict[str, Any] = {}
    failure: list[BaseException] = []
    read_fd, write_fd = os.pipe()
    work = Path(tempfile.mkdtemp(prefix="nexus-backup-", dir=out_path.parent))

    def _produce() -> None:
        try:
            with os.fdopen(write_fd, "wb") as sink:
                result.update(
                    _write_tar(sink, home, work, header, include_models, skip, progress)
                )
        except BaseException as exc:  # noqa: BLE001 — re-raised in the caller thread
            failure.append(exc)

    producer = threading.Thread(target=_produce, name="backup-tar", daemon=True)
    producer.start()
    partial = out_path.with_name(out_path.name + ".partial")
    try:
        try:
            with os.fdopen(read_fd, "rb") as source:
                fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as sink:
                    pyrage.encrypt_io(source, sink, [target])
        finally:
            producer.join()
        if failure:
            raise BackupError(f"backup failed: {failure[0]}") from failure[0]
        os.replace(partial, out_path)
    finally:
        partial.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)
    return result


def _safe_name(name: str) -> str:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise BackupError(f"unsafe path in archive: {name}")
    return str(path)


def extract(path: Path, identity: str, dest: Path) -> dict[str, Any]:
    """Decrypts into ``dest`` and checks every file against the manifest.

    Only regular files are written here; directories and symlinks come from the manifest
    and are created by the caller, so nothing is ever written through a link.
    """
    key = pyrage.x25519.Identity.from_str(identity)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    failure: list[BaseException] = []
    read_fd, write_fd = os.pipe()

    def _decrypt() -> None:
        try:
            with path.open("rb") as source, os.fdopen(write_fd, "wb") as sink:
                pyrage.decrypt_io(source, sink, [key])
        except BaseException as exc:  # noqa: BLE001 — re-raised in the caller thread
            failure.append(exc)

    worker = threading.Thread(target=_decrypt, name="backup-decrypt", daemon=True)
    worker.start()
    hashes: dict[str, str] = {}
    manifest: dict[str, Any] | None = None
    error: Exception | None = None
    with os.fdopen(read_fd, "rb") as stream:
        try:
            with tarfile.open(fileobj=stream, mode="r|gz") as tar:
                for member in tar:
                    name = _safe_name(member.name)
                    source = tar.extractfile(member) if member.isreg() else None
                    if source is None:
                        raise BackupError(f"unexpected entry in archive: {name}")
                    if name == MANIFEST:
                        manifest = json.load(source)
                        continue
                    target = dest / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256()
                    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, member.mode & 0o777)
                    with os.fdopen(fd, "wb") as out:
                        while chunk := source.read(1024 * 1024):
                            digest.update(chunk)
                            out.write(chunk)
                    hashes[name] = digest.hexdigest()
            while stream.read(1024 * 1024):  # drain: age detects truncation at the end
                pass
        except (tarfile.TarError, OSError, EOFError, ValueError, BackupError) as exc:
            error = exc
    worker.join()
    if isinstance(error, BackupError):
        raise error
    if failure and not isinstance(failure[0], BrokenPipeError):
        raise BackupError(f"cannot decrypt (wrong kit or corrupt file): {failure[0]}")
    if error is not None or manifest is None:
        raise BackupError(f"corrupt archive: {error or 'manifest missing'}")
    if manifest.get("files") != hashes:
        raise BackupError("integrity check failed: files differ from the manifest")
    return manifest


_CRITICAL_DBS = ("platform.db", "knowledge.db")


def database_problems(root: Path) -> list[str]:
    """Raises when an instance database is broken; other broken files are only reported
    (a damaged file in one vault must never make the whole backup unrestorable)."""
    broken = check_databases(root)
    fatal = [p for p in broken if p in _CRITICAL_DBS]
    if fatal:
        raise BackupError(f"corrupt databases inside the backup: {', '.join(fatal)}")
    return [f"damaged database, restored as it was: {p}" for p in broken]


def check_databases(root: Path) -> list[str]:
    """``PRAGMA quick_check`` on every database under ``root``; returns the broken ones."""
    broken = []
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file() or not is_sqlite(path):
            continue
        try:
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    broken.append(str(path.relative_to(root)))
        except sqlite3.DatabaseError as exc:
            # custom tokenizers/extensions are not corruption
            if "no such" not in str(exc):
                broken.append(str(path.relative_to(root)))
    return broken
