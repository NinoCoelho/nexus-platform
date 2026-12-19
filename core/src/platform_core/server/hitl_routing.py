# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""HITL prompt routing across surfaces.

Decides which surface "owns" a session's HITL prompts so a question asked
during a turn pops up only in the surface the turn originated from —
never duplicated everywhere:

- Chrome side-panel sessions → the panel owns the prompt. ``POST
  /chat/stream`` stamps brand-new sessions created by the panel with the
  ``sessions.context`` prefix ``CHROME_PANEL_CONTEXT`` (panel sends
  ``surface: "chrome-extension"``), so ownership survives daemon restarts
  without extra state. The web UI's global approval popup, the pending
  recovery listing, and web push / APNs all stay silent for these. The
  prompt is still recoverable where answerable: the panel re-renders it
  on reopen (``loadHistory`` → ``sess.pending``), the per-session events
  channel and the in-chat recovery work when the session is opened on
  the web, and the bell history row is still written (audit).

``suppress_web_prompt`` is the single predicate used by the global
notifications channel (``routes/notifications.py``) and the push fan-out
(``pubsub._on_global_hitl_event``). Best-effort: any failure reads as
"not suppressed" so a prompt still surfaces somewhere rather than
vanishing.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

# ``sessions.context`` prefix stamped on sessions created by the Chrome
# side panel (chat_stream._SURFACE_CONTEXTS). Prefix match so the string
# can be extended later (e.g. with tab info) without breaking the check.
CHROME_PANEL_CONTEXT = "Chrome side panel"

# The kinds ``suppress_web_prompt`` is about. Ownership transfers a *question*
# to another surface; it does not make the session's activity invisible. The
# global channel also carries non-prompt kinds (job_started/job_done,
# browser_event, voice_ack, settings_changed, turn_started/turn_settled) and
# those must reach the web UI for every session regardless of who owns its
# prompts — otherwise a background turn shows no running-task row and no
# "bot is working" state, and the SQLite lookup below runs on traffic that
# never needed it.
PROMPT_KINDS = frozenset({
    "user_request",
    "user_request_auto",
    "user_request_cancelled",
    "user_request_answered",
})


def session_is_chrome_panel(session_id: str) -> bool:
    """True when ``session_id`` was created by the Chrome side panel.

    Reads ``sessions.context`` straight from the sessions DB (short-lived
    connection) — the row is the durable ownership record, so gating keeps
    working after restarts and for parked prompts re-published by the
    startup sweep.
    """
    try:
        import sqlite3

        from ..home import sessions_db

        conn = sqlite3.connect(str(sessions_db()))
        try:
            row = conn.execute(
                "SELECT context FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        finally:
            conn.close()
        context = (row[0] or "") if row else ""
        return context.startswith(CHROME_PANEL_CONTEXT)
    except Exception:
        log.debug("hitl_routing: chrome-panel check failed", exc_info=True)
        return False


def suppress_web_prompt(session_id: str, store: object | None = None) -> bool:
    """True when this session's HITL prompts belong to another surface.

    The web UI must not duplicate prompts that a different surface
    delivers: the Chrome side panel (context prefix). Used by the global
    notifications SSE, ``/notifications/pending`` and the web push / APNs
    fan-out. The bell history is never suppressed.

    When ``store`` is given and no side panel is currently subscribed to the
    session, ownership is moot — nobody on the panel can answer — so the
    prompt is NOT suppressed and surfaces on the web/push instead of
    vanishing (``panel_subscribers`` is the live count of panel clients).
    """
    if not session_is_chrome_panel(session_id):
        return False
    counter = getattr(store, "panel_subscribers", None)
    if callable(counter):
        try:
            if counter(session_id) == 0:
                return False
        except Exception:
            log.debug("hitl_routing: panel_subscribers failed", exc_info=True)
    return True
