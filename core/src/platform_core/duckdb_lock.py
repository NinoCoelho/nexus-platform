# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Lock a DuckDB connection before it runs SQL written by the user or the agent.

Left open, ``SELECT * FROM read_text('/etc/passwd')`` or ``read_csv('<config.toml>')``
passes any "starts with SELECT" check and reads arbitrary host files; ``COPY ... TO``
and ``ATTACH`` write or open them. Two shapes cover every caller:

* :func:`lock_in_memory` — the data is already in tables, so no file access is needed.
* :func:`lock_to_paths` — views read specific files (a vault CSV, its parquet cache);
  only those paths stay reachable.

``lock_configuration`` freezes the settings, so ``SET enable_external_access=true``
fails afterwards. Order matters: ``temp_directory`` and the allow-lists are frozen by
the lock, so they are set first.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any


def _sql_list(items: Iterable[str]) -> str:
    return "[" + ", ".join("'" + s.replace("'", "''") + "'" for s in items) + "]"


def _lock(con: Any, extra: tuple[str, ...] = ()) -> None:
    for stmt in (
        "SET temp_directory=''",
        "SET autoload_known_extensions=false",
        "SET autoinstall_known_extensions=false",
        *extra,
        "SET enable_external_access=false",
        "SET lock_configuration=true",
    ):
        con.execute(stmt)


def lock_in_memory(con: Any) -> None:
    """No file, network or extension access; the connection can only query its tables."""
    _lock(con)


def lock_to_paths(con: Any, files: Iterable[Path] = (), directories: Iterable[Path] = ()) -> None:
    """Allow reading only ``files`` and anything under ``directories``.

    Paths are resolved first so a symlinked home (macOS ``/tmp``) still matches.
    """
    extra: list[str] = []
    resolved_files = [p.resolve().as_posix() for p in files]
    resolved_dirs = [p.resolve().as_posix() for p in directories]
    if resolved_files:
        extra.append(f"SET allowed_paths={_sql_list(resolved_files)}")
    if resolved_dirs:
        extra.append(f"SET allowed_directories={_sql_list(resolved_dirs)}")
    _lock(con, tuple(extra))
