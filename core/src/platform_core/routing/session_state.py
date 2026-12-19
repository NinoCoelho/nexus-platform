"""Per-session routing memory: session affinity + monotonic tier.

Inspired by Bifrost's session affinity: a session stays on the model that
last served it, a binding is dropped as soon as that model fails the session,
and the tier of a conversation never goes down mid-conversation (a cheap
"ok, thanks" must not bounce a long coding session onto a weaker model and
throw away its prompt cache).

Process-local, bounded and TTL'd: losing it only means the next turn routes
from scratch, so there is nothing to persist.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict

TTL_SECONDS = 6 * 3600
MAX_SESSIONS = 2048

_lock = threading.Lock()
_bindings: "OrderedDict[str, tuple[str, float]]" = OrderedDict()


def behind_gateway() -> bool:
    """True when this worker was spawned by the platform gateway (it always injects
    both variables). The gateway's NAIE then owns affinity and the tier ratchet."""
    import os

    return bool(
        os.environ.get("NEXUS_PLATFORM_GATEWAY_URL", "").strip()
        and os.environ.get("NEXUS_INSTANCE_TOKEN", "").strip()
    )


def affinity_enabled(setting: str) -> bool:
    """Resolve ``[routing.auto].session_affinity`` (auto|on|off)."""
    if setting == "on":
        return True
    if setting == "off":
        return False
    return not behind_gateway()


def get(session_id: str, *, now: float | None = None) -> str | None:
    """Model bound to the session, or None (missing / expired)."""
    if not session_id:
        return None
    t = time.monotonic() if now is None else now
    with _lock:
        item = _bindings.get(session_id)
        if item is None:
            return None
        model, ts = item
        if t - ts > TTL_SECONDS:
            del _bindings[session_id]
            return None
        return model


def bind(session_id: str, model: str, *, now: float | None = None) -> None:
    if not session_id or not model:
        return
    t = time.monotonic() if now is None else now
    with _lock:
        _bindings[session_id] = (model, t)
        _bindings.move_to_end(session_id)
        while len(_bindings) > MAX_SESSIONS:
            _bindings.popitem(last=False)


def drop_if(session_id: str, model: str) -> None:
    """Forget the binding when it still points at ``model`` (the one that
    just failed) — a session is never held on a model that failed it."""
    with _lock:
        item = _bindings.get(session_id)
        if item is not None and item[0] == model:
            del _bindings[session_id]


def forget(session_id: str) -> None:
    """Reset the session's routing memory (manual context clear): the next
    turn is routed from scratch, so a lower tier is allowed again."""
    if not session_id:
        return
    with _lock:
        _bindings.pop(session_id, None)


def clear() -> None:
    with _lock:
        _bindings.clear()
