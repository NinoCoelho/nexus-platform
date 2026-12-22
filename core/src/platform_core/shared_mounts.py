# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared-folder mounts: folders the gateway granted to this worker's user.

The gateway is the authority for who may see a shared folder and with which role
(``reader`` | ``editor`` | ``manager``). It delivers ``{name: {"path", "role"}}`` in
``NEXUS_PLATFORM_SHARED_MOUNTS`` at spawn and live via ``PUT /internal/shared-mounts``.
Like the connections overlay it lives in memory only and is never written to disk.

In the vault a mount appears as ``Shared/<name>/...``. Resolution is lexical on the
virtual prefix and then ``realpath``-contained inside the mount directory (no symlinks
are created in the user's vault). The worker only enforces the *role* (a reader cannot
write); the grant itself was already decided by the gateway.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ENV_VAR = "NEXUS_PLATFORM_SHARED_MOUNTS"
PREFIX = "Shared"
ROLES = ("reader", "editor", "manager")
_NAME_RE = re.compile(r"^[^\W_][\w .-]{0,63}$")

_lock = threading.Lock()
_mounts: dict[str, dict[str, str]] = {}
_loaded = False


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name)) and ".." not in name and not name.endswith(".")


def _parse(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for name, spec in raw.items():
        if not isinstance(spec, dict) or not valid_name(str(name)):
            continue
        path, role = spec.get("path"), spec.get("role")
        if isinstance(path, str) and path and role in ROLES:
            out[str(name)] = {"path": path, "role": role}
    return out


def _ensure_loaded() -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        text = os.environ.get(ENV_VAR, "")
        if text:
            try:
                _mounts.update(_parse(json.loads(text)))
            except ValueError:
                log.warning("shared mounts: %s is not valid JSON; ignored", ENV_VAR)


def set_mounts(raw: Any) -> dict[str, list[str]]:
    """Replace the whole set. Returns which names were added / removed / kept."""
    global _loaded
    new = _parse(raw)
    with _lock:
        _loaded = True
        old = set(_mounts)
        diff = {
            "added": sorted(set(new) - old),
            "removed": sorted(old - set(new)),
            "kept": sorted(old & set(new)),
        }
        _mounts.clear()
        _mounts.update(new)
    return diff


def mounts() -> dict[str, dict[str, str]]:
    _ensure_loaded()
    with _lock:
        return {k: dict(v) for k, v in _mounts.items()}


def split(rel: str) -> tuple[str, str] | None:
    """``Shared/<name>/rest`` -> ``(name, rest)`` when ``<name>`` is a live mount.

    ``rel`` is already vault-normalized (no ``vault://``, no leading slash). A
    ``Shared/`` path whose name is not mounted returns None and falls through to the
    user's own vault, so a personal folder called ``Shared`` keeps working.
    """
    parts = rel.split("/")
    if len(parts) < 2 or parts[0] != PREFIX:
        return None
    if parts[1] not in mounts():
        return None
    return parts[1], "/".join(parts[2:])


def role_of(name: str) -> str | None:
    m = mounts().get(name)
    return m["role"] if m else None


def can_write(role: str | None) -> bool:
    return role in ("editor", "manager")


def resolve(rel: str) -> Path | None:
    """Real path for a ``Shared/<name>/...`` path, or None when it is not a mount path.

    Raises ValueError when the path escapes the mount directory.
    """
    hit = split(rel)
    if hit is None:
        return None
    name, rest = hit
    base = Path(os.path.realpath(mounts()[name]["path"]))
    full = Path(os.path.realpath(base / rest))
    try:
        full.relative_to(base)
    except ValueError:
        raise ValueError(f"path {rel!r} escapes shared folder {name!r}") from None
    return full


def assert_writable(*rels: str, allow_root: bool = False) -> None:
    """Raise PermissionError for a write into a read-only mount, or on the mount root
    (unless ``allow_root``, used by create_folder where the root already exists)."""
    for rel in rels:
        hit = split(rel)
        if hit is None:
            continue
        name, rest = hit
        if not can_write(role_of(name)):
            raise PermissionError(f"shared folder {name!r} is read-only for you")
        if not allow_root and not rest.strip("/"):
            raise PermissionError(f"the shared folder root {name!r} cannot be replaced or removed here")


# --- write serialization --------------------------------------------------------
# Several workers (one per user) edit the same shared kanban/calendar file with a
# read-modify-write. An advisory flock on a sidecar file (outside the shared folder,
# so it never shows up in the vault) makes those edits take turns instead of losing one.

LOCK_TIMEOUT_S = 20.0
_held = threading.local()


@contextlib.contextmanager
def file_lock(rel: str):
    """Exclusive, re-entrant cross-process lock for a ``Shared/<name>/...`` path.

    No-op for personal paths (a single worker owns them) and where ``fcntl`` is missing.
    Raises ``TimeoutError`` instead of waiting forever on a stuck writer.
    """
    try:
        import fcntl
    except ImportError:  # pragma: no cover - non-POSIX
        yield
        return
    hit = split(rel)
    root = resolve(rel) if hit else None
    if hit is None or root is None:
        yield
        return
    name, rest = hit
    held = getattr(_held, "keys", None)
    if held is None:
        held = _held.keys = set()
    key = (name, rest)
    if key in held:
        yield
        return
    mount_dir = Path(mounts()[name]["path"])
    lock_dir = mount_dir.parent / ".locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(f"{mount_dir.name}/{rest}".encode()).hexdigest()[:20]
    fd = os.open(lock_dir / f"{digest}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Shared/{name}/{rest} is being edited by someone else; try again"
                    ) from None
                time.sleep(0.05)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def locked(fn):
    """Decorator: run ``fn(path, ...)`` under ``file_lock(path)`` (first argument is the vault path)."""

    @functools.wraps(fn)
    def wrapper(path, *args, **kwargs):
        from . import vault

        with file_lock(vault.normalize_rel(path)):
            return fn(path, *args, **kwargs)

    return wrapper
