# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""What goes into a backup: the whole platform home minus path-anchored exclusions."""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .errors import BackupError

# relative to the home; anchored so that e.g. a vault folder called "models" is kept
_EXCLUDE_ALWAYS = (
    "ipc",
    "run",
    "logs",
    "egress",
    "catalog",
    "venvs",
    "backups",
    ".restore",
    ".pre-restore-*",
    "users/*/.nexus-platform/venvs",
    "users/*/.nexus-platform/cache",
    "users/*/.duckdb/extensions",
    "users/*/terminal-workspace/.cache",
)
_EXCLUDE_MODELS = (
    "models",
    "ocr-model",
    "users/*/.nexus-platform/models",
    "users/*/.nexus-platform/tts",
    "users/*/.nexus-platform/llama",
    "users/*/.nexus/models",  # legacy layout
)


def exclusions(include_models: bool) -> tuple[str, ...]:
    return _EXCLUDE_ALWAYS if include_models else _EXCLUDE_ALWAYS + _EXCLUDE_MODELS


def is_excluded(rel: str, patterns: tuple[str, ...]) -> bool:
    parts = rel.split("/")
    for pattern in patterns:
        want = pattern.split("/")
        if len(want) == len(parts) and all(map(fnmatch.fnmatchcase, parts, want)):
            return True
    return False


@dataclass
class Entry:
    rel: str
    path: Path
    kind: str  # file | dir | symlink


_CRITICAL = ("jwt_secret", "platform.db")


def _follows(rel: str) -> bool:
    """Links standing for platform data (moved to another volume) are archived as content."""
    parts = rel.split("/")
    if len(parts) == 1:
        return True
    if parts[0] != "users":
        return False
    return len(parts) == 2 or (len(parts) <= 4 and parts[2] == ".nexus-platform")


def walk(
    home: Path,
    include_models: bool,
    skip: tuple[Path, ...] = (),
    warnings: list[str] | None = None,
) -> Iterator[Entry]:
    patterns = exclusions(include_models)
    skipped = {os.path.abspath(p) for p in skip}
    warnings = warnings if warnings is not None else []
    real_home = os.path.realpath(home)
    visited = {real_home}
    outside: list[str] = []

    def _walk(directory: Path, prefix: str) -> Iterator[Entry]:
        try:
            items = sorted(os.scandir(directory), key=lambda e: e.name)
        except FileNotFoundError:
            return  # removed while we were walking
        except PermissionError:
            if not prefix:
                raise
            warnings.append(f"unreadable, not included: {prefix}")
            return
        for item in items:
            rel = prefix + item.name
            if is_excluded(rel, patterns) or os.path.abspath(item.path) in skipped:
                continue
            path = Path(item.path)
            if item.is_symlink():
                real = os.path.realpath(item.path)
                if real == real_home or real.startswith(real_home + os.sep):
                    yield Entry(rel, path, "symlink")
                elif not _follows(rel):
                    outside.append(rel)
                    yield Entry(rel, path, "symlink")
                elif os.path.isdir(real) and real not in visited:
                    visited.add(real)
                    yield Entry(rel, path, "dir")
                    yield from _walk(path, rel + "/")
                elif os.path.isfile(real):
                    yield Entry(rel, path, "file")
                elif rel in _CRITICAL:
                    raise BackupError(f"{rel} is a broken link: {real}")
                else:
                    warnings.append(f"broken or repeated link, not included: {rel}")
            elif item.is_dir(follow_symlinks=False):
                yield Entry(rel, path, "dir")
                yield from _walk(path, rel + "/")
            elif item.is_file(follow_symlinks=False):
                yield Entry(rel, path, "file")  # sockets and fifos are runtime only

    yield from _walk(home, "")
    if outside:
        shown = ", ".join(outside[:10])
        warnings.append(
            f"{len(outside)} link(s) point outside the home, their content is not included: {shown}"
        )


@dataclass
class External:
    files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def external_files(home: Path) -> External:
    """Files referenced by configuration that live outside the home (APNs keys)."""
    found = External()
    configs = [home / "platform.toml", home / "config.toml"]
    for cfg in configs:
        try:
            raw = tomllib.loads(cfg.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            found.warnings.append(f"unreadable config: {cfg}")
            continue
        apns = (raw.get("push") or {}).get("apns") or {}
        classifier = (raw.get("routing") or {}).get("classifier") or {}
        referenced = [apns.get("key_path")]
        referenced += [classifier.get(k) for k in ("model_path", "tokenizer_path", "spm_path")]
        for value in filter(None, referenced):
            path = Path(str(value)).expanduser()
            if not path.is_absolute() or path.is_relative_to(home):
                continue
            if value == apns.get("key_path") and path.is_file():
                found.files.append(path)
            else:
                found.warnings.append(f"not included, restore it by hand: {path}")
    return found


def host_info() -> dict[str, str]:
    """Service units and environment of this host, kept as reference for a rebuild."""
    env = {k: v for k, v in os.environ.items() if k.startswith("NEXUS_")}
    out = {"env.json": json.dumps(env, indent=2, sort_keys=True)}
    if sys.platform.startswith("linux"):
        for scope in ([], ["--user"]):
            try:
                units = subprocess.run(
                    ["systemctl", *scope, "cat", "--no-pager", "nexus*"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if units.stdout.strip():
                out[f"systemd{'-user' if scope else ''}.txt"] = units.stdout
    return out
