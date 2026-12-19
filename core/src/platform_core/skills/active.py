# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Active skill of the session — input for the ``terminal`` destination (``runs_on``).

``skill_view`` records here the ``runs_on`` of the skill the agent just
opened; the bridge proxy (worker) reads it and sends it to the gateway in the BODY of the dispatch
(never in ``args``, which the model controls). "Active" = the last skill opened in the
session. In memory, bounded: losing the state only makes the gateway ask
again (safe side).
"""

from __future__ import annotations

from collections import OrderedDict

_MAX_SESSIONS = 256
_active: OrderedDict[str, str] = OrderedDict()


def note(session_id: str, runs_on: str) -> None:
    if not session_id:
        return
    _active[session_id] = runs_on
    _active.move_to_end(session_id)
    while len(_active) > _MAX_SESSIONS:
        _active.popitem(last=False)


def runs_on(session_id: str) -> str | None:
    return _active.get(session_id) if session_id else None


def clear(session_id: str) -> None:
    _active.pop(session_id, None)
