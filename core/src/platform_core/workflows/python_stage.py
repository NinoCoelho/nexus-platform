# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The ``python`` stage: limits and the slot for whoever can actually run code.

The core never executes the script. The worker registers a runner that sends it
to the gateway's server sandbox; without one the stage fails.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

MAX_CODE_BYTES = 64_000
MAX_INPUT_BYTES = 4_000_000

# {code, inputs, timeout_seconds, workflow_id, stage_id} -> {result, stdout}
Runner = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]

_runner: Runner | None = None


def set_runner(runner: Runner | None) -> None:
    global _runner
    _runner = runner


def get_runner() -> Runner | None:
    return _runner


def file_error(path: object) -> str | None:
    """Why ``file:`` is not acceptable, or ``None``.

    ``Shared/`` is refused: someone else could change code that runs with this
    user's credentials.
    """
    if not isinstance(path, str) or not path.endswith(".py"):
        return "'file' must be a vault path ending in .py"
    parts = path.split("/")
    if "\\" in path or any(p in ("", ".", "..") for p in parts):
        return "'file' must be a plain relative vault path"
    if parts[0].lower() == "shared":
        return "'file' cannot be in a shared folder"
    return None
