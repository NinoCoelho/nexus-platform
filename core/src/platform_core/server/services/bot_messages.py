# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Asynchronous messages from the bots, and the notices that go with them.

Background work (a card, a workflow, a scheduled event) runs in a hidden session, so its
outcome used to be invisible unless the user went looking. This service writes the outcome
into the bot's OWN chat and then tells the gateway, which keeps the unread mark and puts a
card on the user's screen (satellite).

Everything goes through one durable outbox (``notice_outbox`` in the sessions DB), drained in
order by a single task:

* ``message`` — append to the chat, then notify. The append waits while the chat has a turn in
  flight or is being cleared: a turn rewrites the whole history when it ends, so writing under
  it would lose the message. It is also checked once afterwards, because a turn that was
  *starting* may have loaded the history just before the append.
* ``notice``  — a question, approval or alarm: only the notification.
* ``resolve`` — the question was answered or is gone: the pending notice goes away.

Without a gateway (tests, CLI) the chat part still works and the rest is dropped.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from ... import i18n
from ..events import SessionEvent

log = logging.getLogger(__name__)

#: Payload -> True when the gateway took it. ``op`` is "notice" or "resolve".
Sender = Callable[[str, dict[str, Any]], Awaitable[bool]]

MAX_PER_RUN = 3
MESSAGE_ORIGIN = "notice"
_FAILURE_WINDOW_S = 6 * 3600  # the same job failing over and over is said once
_VERIFY_AFTER_S = 4.0
_KEEP_DONE_S = 7 * 86400
_MAX_ATTEMPTS = 200  # with the 60 s ceiling, hours of a gateway that is away
_ACTIVITY = frozenset({
    "user_request", "user_request_answered", "user_request_cancelled", "calendar_alarm",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS notice_outbox (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    op          TEXT NOT NULL,
    state       TEXT NOT NULL DEFAULT 'queued',
    kind        TEXT NOT NULL DEFAULT '',
    project_id  TEXT NOT NULL DEFAULT '',
    session_id  TEXT NOT NULL DEFAULT '',
    run_session TEXT NOT NULL DEFAULT '',
    dedupe_key  TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    payload     TEXT NOT NULL DEFAULT '{}',
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_at     REAL NOT NULL DEFAULT 0,
    written_at  REAL NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS notice_outbox_state_idx ON notice_outbox(state, id);
CREATE INDEX IF NOT EXISTS notice_outbox_run_idx ON notice_outbox(run_session);
"""

_sender: Sender | None = None
_service: "BotMessages | None" = None


def set_sender(fn: Sender | None) -> None:
    """Installed by the host (the platform worker) — how notices reach the gateway."""
    global _sender
    _sender = fn


def get_service() -> "BotMessages | None":
    return _service


def set_service(svc: "BotMessages | None") -> None:
    global _service
    _service = svc


def _t(key: str, **kw: Any) -> str:
    return i18n.t(f"notices.{key}", i18n.current_language(), **kw)


class BotMessages:
    def __init__(self, store: Any) -> None:
        self._store = store
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._wake: asyncio.Event | None = None

    # ── lifecycle ────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Startup: drain what a previous process left and drop questions nobody can answer."""
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._store.notice_hook = self.on_event
        self._db().execute(
            "DELETE FROM notice_outbox WHERE state='done' AND created_at < ?",
            (time.time() - _KEEP_DONE_S,),
        )
        self._db().commit()
        live = [f"hitl:{r['request_id']}" for r in self._store.list_all_pending()]
        self._enqueue("resolve", payload={"prefix": "hitl:", "keep": live})
        self._task = self._loop.create_task(self._run(), name="notice-outbox")

    async def stop(self) -> None:
        self._store.notice_hook = None
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    # ── producers ────────────────────────────────────────────────────────────

    def deliver(
        self, *, title: str, summary: str, body: str = "", run_session: str = "",
        project_id: str | None = None, kind: str = "bot_message", dedupe_key: str = "",
        since: float = 0.0,
    ) -> dict[str, Any]:
        """Queue a message for the bot's chat. Returns ``{"ok": …}`` for the tool."""
        title, summary = " ".join(title.split())[:120], summary.strip()[:500]
        if kind == "bot_message" and run_session and self._count(run_session, since) >= MAX_PER_RUN:
            return {"ok": False, "error": f"already delivered {MAX_PER_RUN} messages in this run"}
        if dedupe_key and self._recent(dedupe_key):
            return {"ok": True, "duplicate": True}
        content = f"**{title}**\n\n{summary}"
        if body.strip() and body.strip() != summary:
            content += f"\n\n{body.strip()}"
        if run_session:
            content += f"\n\n[{_t('see_run')}](#/chat/{run_session}?peek=1)"
        self._enqueue(
            "message", kind=kind, project_id=project_id or "", run_session=run_session,
            dedupe_key=dedupe_key, content=content,
            payload={"kind": kind, "title": title, "body": summary,
                     "dedupe_key": f"message:{uuid.uuid4().hex}"},
        )
        return {"ok": True}

    def deliver_failure(
        self, *, what: str, reason: str, run_session: str, project_id: str | None, dedupe_key: str,
        since: float = 0.0,
    ) -> None:
        """A background run broke. Fixed text, no LLM; silent if the bot already spoke."""
        if run_session and self._count(run_session, since):
            return
        self.deliver(
            kind="bot_failure", title=_t("failed_title", what=what[:80]),
            summary=_t("failed_body", reason=(reason or "?")[:300]),
            run_session=run_session, project_id=project_id, dedupe_key=dedupe_key,
        )

    def ask(self, *, key: str, title: str, prompt: str, ref: dict[str, Any]) -> None:
        self._enqueue("notice", dedupe_key=key, payload={
            "kind": "hitl", "title": title[:120], "body": prompt[:500], "dedupe_key": key, "ref": ref,
        })

    def resolve(self, key: str) -> None:
        self._enqueue("resolve", payload={"dedupe_key": key})

    def on_event(self, session_id: str, kind: str, data: dict[str, Any]) -> None:
        """Global channel → notices. Called by ``PubSubMixin.publish`` from any thread."""
        if kind not in _ACTIVITY:
            return
        rid = str(data.get("request_id") or "")
        if kind == "calendar_alarm":
            occ = data.get("occurrence_start") or data.get("start") or ""
            self._enqueue("notice", payload={
                "kind": "alarm", "title": str(data.get("title") or "")[:120],
                "body": str(data.get("body") or "")[:300],
                "dedupe_key": f"alarm:{data.get('event_id')}:{occ}",
                "ref": {"item_kind": "calendar_event", "path": data.get("path") or "",
                        "item_id": data.get("event_id") or ""},
            })
        elif not rid:
            return
        elif kind == "user_request":
            from ..hitl_routing import suppress_web_prompt

            if suppress_web_prompt(session_id, self._store):
                return
            form = data.get("kind") or "confirm"
            bot = self._bot_of(session_id)
            ref: dict[str, Any] = {
                "session_id": session_id, "request_id": rid, "form": form, "bot": bot,
                # never the fields of a form: they may ask for secrets
                "choices": [str(c)[:80] for c in (data.get("choices") or [])][:6],
            }
            if form == "confirm" and data.get("timeout_seconds"):  # never parks: it really expires
                ref["expires_at"] = time.time() + float(data["timeout_seconds"])
            self.ask(key=f"hitl:{rid}", title=_t("needs_you", bot=bot.get("name") or "Nexus"),
                     prompt=str(data.get("form_title") or data.get("prompt") or ""), ref=ref)
        else:
            self.resolve(f"hitl:{rid}")

    # ── outbox ───────────────────────────────────────────────────────────────

    def _db(self) -> Any:
        return self._store._loom._db

    def _enqueue(self, op: str, *, kind: str = "", project_id: str = "", run_session: str = "",
                 dedupe_key: str = "", content: str = "", payload: dict[str, Any]) -> None:
        self._db().execute(
            "INSERT INTO notice_outbox(op, kind, project_id, run_session, dedupe_key, content,"
            " payload, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (op, kind, project_id, run_session, dedupe_key, content,
             json.dumps(payload, ensure_ascii=False, default=str), time.time()),
        )
        self._db().commit()
        if self._loop is not None and self._wake is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)

    def _count(self, run_session: str, since: float) -> int:
        return int(self._db().execute(
            "SELECT COUNT(*) FROM notice_outbox WHERE op='message' AND run_session=? AND created_at>=?",
            (run_session, since),
        ).fetchone()[0])

    def _recent(self, dedupe_key: str) -> bool:
        return self._db().execute(
            "SELECT 1 FROM notice_outbox WHERE op='message' AND dedupe_key=? AND created_at>?",
            (dedupe_key, time.time() - _FAILURE_WINDOW_S),
        ).fetchone() is not None

    def _set(self, row_id: int, **cols: Any) -> None:
        self._db().execute(
            f"UPDATE notice_outbox SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
            (*cols.values(), row_id),
        )
        self._db().commit()

    async def _run(self) -> None:
        assert self._wake is not None
        while True:
            self._wake.clear()
            try:
                waiting = await self.drain()
            except Exception:  # noqa: BLE001 — one bad row must not end the outbox
                log.exception("notice outbox pass failed")
                waiting = True
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1.5 if waiting else 3600)
            except asyncio.TimeoutError:
                pass

    async def drain(self) -> bool:
        """One pass, oldest first. True when something still has to wait."""
        rows = self._db().execute(
            "SELECT id, op, state, kind, project_id, session_id, run_session, content, payload,"
            " attempts, next_at, written_at FROM notice_outbox WHERE state != 'done' ORDER BY id LIMIT 200"
        ).fetchall()
        waiting = False
        gateway_down = False
        for r in rows:
            row_id, op, state = r[0], r[1], r[2]
            session_id, payload, now = r[5], json.loads(r[8]), time.time()
            if op == "message" and state == "queued":
                target = self._target(r[4], r[6])
                if self._busy(target):
                    waiting = True
                    continue
                # Check and write without an await in between: no turn can start here.
                self._append(target, r[7])
                session_id, state = target, "in_chat"
                self._set(row_id, session_id=target, state=state, written_at=now)
                self._store.publish(target, SessionEvent(kind="chat_message", data={"kind": r[3]}))
            if state in ("queued", "in_chat"):
                if op == "message":
                    payload["ref"] = {"session_id": session_id, "run_session": r[6],
                                      "bot": self._bot_of(session_id)}
                if now < r[10] or gateway_down:  # keep the order: nothing overtakes a failed send
                    waiting = gateway_down = True
                    continue
                if not await self._send(op, payload):
                    attempts = r[9] + 1
                    if attempts >= _MAX_ATTEMPTS:
                        log.warning("notice %s given up after %d attempts", row_id, attempts)
                        self._set(row_id, state="done")
                        continue
                    self._set(row_id, attempts=attempts, next_at=now + min(2 ** min(attempts, 6), 60))
                    waiting = gateway_down = True
                    continue
                state = "notified" if op == "message" else "done"
                self._set(row_id, state=state)
            if state == "notified":
                written = self._db().execute(
                    "SELECT written_at FROM notice_outbox WHERE id=?", (row_id,)).fetchone()[0]
                if time.time() - written < _VERIFY_AFTER_S or self._busy(session_id):
                    waiting = True
                    continue
                if not self._present(session_id, r[7]):
                    log.info("notice %s was overwritten by a starting turn; writing it again", row_id)
                    self._append(session_id, r[7])
                    self._store.publish(session_id, SessionEvent(kind="chat_message", data={"kind": r[3]}))
                self._set(row_id, state="done")
        return waiting

    async def _send(self, op: str, payload: dict[str, Any]) -> bool:
        if _sender is None:
            return True
        try:
            return await _sender("resolve" if op == "resolve" else "notice", payload)
        except Exception as exc:  # noqa: BLE001 — retried by the outbox
            log.warning("notice not delivered to the gateway: %s", type(exc).__name__)
            return False

    # ── the chat ─────────────────────────────────────────────────────────────

    def _target(self, project_id: str, run_session: str) -> str:
        if project_id:
            return str(self._store.main_session_for_bot(project_id).id)
        from ...coordinator import get_service as coordinator

        svc = coordinator()
        if svc is not None:
            return str(svc.ensure_session())
        return run_session or str(self._store.create().id)

    @staticmethod
    def _busy(session_id: str) -> bool:
        from .background_turn import is_running
        from .chat_turn_runner import get_running_turn, is_clearing

        return (get_running_turn(session_id) is not None or is_clearing(session_id)
                or is_running(session_id))

    def _append(self, session_id: str, content: str) -> None:
        from ...agent.llm import ChatMessage, Role

        session = self._store.get(session_id)
        history = list(session.history) if session is not None else []
        self._store.replace_history(
            session_id, [*history, ChatMessage(role=Role.ASSISTANT, content=content)],
            origins=[None] * len(history) + [MESSAGE_ORIGIN],
        )

    def _present(self, session_id: str, content: str) -> bool:
        return self._db().execute(
            "SELECT 1 FROM messages WHERE session_id=? AND role='assistant' AND content=? LIMIT 1",
            (session_id, content),
        ).fetchone() is not None

    def _bot_of(self, session_id: str) -> dict[str, str]:
        """``{id, name, handle}`` of the bot that owns a session; the master when none does."""
        try:
            from ..project_store import ProjectStore

            proj = ProjectStore(self._store._db_path).get_project_for_session(session_id)
            if proj is not None:
                return {"id": str(proj.id), "name": str(proj.name), "handle": str(proj.handle or "")}
            from ...agent.bots import coordinator_identity

            ident = coordinator_identity() or {}
            return {"id": "main", "name": str(ident.get("name") or "Nexus"),
                    "handle": str(ident.get("handle") or "")}
        except Exception:  # noqa: BLE001 — a name is decoration
            log.debug("notice: bot lookup failed", exc_info=True)
            return {"id": "main", "name": "Nexus", "handle": ""}
