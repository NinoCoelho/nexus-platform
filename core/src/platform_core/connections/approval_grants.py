# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""When a data-changing call may run without a card.

Holds the state behind ``openapi_adapter.request_approval``: the YOLO settings getter,
the per-workflow "automatic execution" getter, the chat "yes to all" grants (memory only,
they die with the worker) and which connector actions only read.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from collections.abc import Callable, Iterable

GRANT_TTL_S = 30 * 60

_grants: dict[str, float] = {}  # session id -> monotonic expiry
_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_read_actions: dict[str, frozenset[str]] = {}
_yolo: Callable[..., bool] | None = None
_workflow_auto: Callable[[str], bool] | None = None


def set_yolo(getter: Callable[..., bool] | None) -> None:
    """``getter(unattended)``: ``None`` picks chat or scheduled from the current turn."""
    global _yolo
    _yolo = getter


def yolo(unattended: bool | None = None) -> bool:
    return bool(_yolo and _yolo(unattended))


def set_workflow_auto(getter: Callable[[str], bool] | None) -> None:
    global _workflow_auto
    _workflow_auto = getter


def workflow_auto(workflow_id: str) -> bool:
    return bool(_workflow_auto and _workflow_auto(workflow_id))


def grant(session_id: str, ttl_s: float = GRANT_TTL_S) -> None:
    _grants[session_id] = time.monotonic() + ttl_s


def remaining(session_id: str) -> int:
    """Seconds left on the session's grant (0 = none)."""
    left = _grants.get(session_id, 0.0) - time.monotonic()
    if left <= 0:
        _grants.pop(session_id, None)
        return 0
    return int(left) + 1


def revoke(session_id: str) -> None:
    _grants.pop(session_id, None)


def lock(session_id: str) -> asyncio.Lock:
    """One card at a time per session, so parallel calls see a fresh "yes to all"."""
    found = _locks.get(session_id)
    if found is None:
        found = _locks[session_id] = asyncio.Lock()
    return found


def register_read_actions(tool: str, actions: Iterable[str]) -> None:
    """A connector tool declares which of its actions never ask (all the others do)."""
    _read_actions[tool] = frozenset(actions)


def writes(tool: str, action: object) -> bool:
    """Whether a ``tool`` step with this ``action`` would ask for approval. A templated
    or missing action counts as a write."""
    reads = _read_actions.get(tool)
    return reads is not None and not (isinstance(action, str) and action in reads)
