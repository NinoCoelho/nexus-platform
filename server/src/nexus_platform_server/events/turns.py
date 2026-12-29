# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Who polls: the standalone producer process when it runs, otherwise the gateway.

One file lock per provider. The producer keeps its lock for life; the gateway takes it for
one pass at a time, so it stands in whenever the producer is down, with nothing to configure."""

from __future__ import annotations

import contextlib
import fcntl
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

Turn = Callable[[], contextlib.AbstractContextManager[bool]]


def try_lock(home: Path, name: str) -> IO[str] | None:
    """The open, locked file (closing it releases), or None when another process holds it."""
    run = home / "run"
    run.mkdir(parents=True, exist_ok=True)
    fh = (run / f"producer-{name}.lock").open("a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def shared_turn(home: Path, name: str) -> Turn:
    @contextlib.contextmanager
    def turn() -> Iterator[bool]:
        fh = try_lock(home, name)
        try:
            yield fh is not None
        finally:
            if fh is not None:
                fh.close()

    return turn


@contextlib.contextmanager
def always() -> Iterator[bool]:
    yield True
