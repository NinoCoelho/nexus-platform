# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Takes queued events to the user's worker and follows each delivery to its end.

The worker decides which workflows match and runs them; this loop only asks. Anything that
cannot run stays in the queue with a ``block_key`` and is tried again."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from ..backup.boot import schedulers_paused
from ..capabilities import flag_allowed
from ..supervisor import OffboardedUserError
from .store import EventStore

log = logging.getLogger(__name__)

TICK_S = 2.0
PRUNE_EVERY_S = 3600.0
USERS_AT_ONCE = 8
RUNNING_CHECK_S = 3.0
WAITING_CHECK_S = 60.0  # a gate waits for a person
POLICY_CHECK_S = 300.0
RATE_WAIT_S = 10.0


def backoff(attempts: int, first: float = 5.0, cap: float = 300.0) -> float:
    return min(cap, first * 2 ** min(attempts, 12))


class Dispatcher:
    def __init__(self, store: EventStore, users: Any, supervisor: Any,
                 paused: Callable[[], bool] | None = None) -> None:
        self._store = store
        self._users = users  # PlatformStore
        self._supervisor = supervisor
        self._paused = paused or (lambda: schedulers_paused(store.path.parent))
        self._wake = asyncio.Event()
        store.on_put = self._wake.set

    async def run_forever(self) -> None:
        pruned = 0.0
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=TICK_S)
            except TimeoutError:
                pass
            self._wake.clear()
            try:
                await self.run_once()
                if self._store.clock() - pruned > PRUNE_EVERY_S:
                    pruned = self._store.clock()
                    self._store.prune()
            except Exception:  # noqa: BLE001 — the loop must outlive any one bad pass
                log.exception("event dispatch pass failed")

    async def run_once(self) -> None:
        if self._paused():
            return  # restore drill: nothing runs
        events = self._store.due_events()
        queued = self._store.due_deliveries(("pending", "blocked"))
        active = self._store.due_deliveries(("running", "waiting"))
        limit = asyncio.Semaphore(USERS_AT_ONCE)

        async def one(uid: str) -> None:
            async with limit:
                try:
                    await self._user(uid, *([r for r in rows if r["user_id"] == uid]
                                            for rows in (events, queued, active)))
                except Exception:  # noqa: BLE001 — one user never stops the others
                    log.warning("event dispatch failed for user %s", uid, exc_info=True)

        await asyncio.gather(*(one(u) for u in {r["user_id"] for r in (*events, *queued, *active)}))

    async def _user(self, uid: str, events: list[dict[str, Any]], queued: list[dict[str, Any]],
                    active: list[dict[str, Any]]) -> None:
        user = self._users.get_user(uid)
        if user is None or user.get("status") == "offboarded":
            self._store.clear_user(uid)
            return
        if user.get("status") != "active":  # held until the account is active again
            self._hold(events, queued + active, POLICY_CHECK_S)
            return
        if user.get("role") != "master" and not flag_allowed(
                self._users.get_plan(str(user.get("plan_id") or "")), "can_workflows"):
            for d in queued:
                self._store.update(d["id"], state="blocked", block_key="policy:can_workflows",
                                   error_code="not_allowed", delay_s=POLICY_CHECK_S)
            self._hold(events, active, POLICY_CHECK_S)
            return
        # a pending gate must not keep waking the worker: it is answered through a live one
        if not self._supervisor.running(uid):
            for d in [a for a in active if a["state"] == "waiting"]:
                self._store.update(d["id"], delay_s=POLICY_CHECK_S)
                active.remove(d)
        if not (events or queued or active):
            return
        try:
            handle = await self._supervisor.ensure(uid)
            for d in active:
                await self._check(handle, d)
            for e in events:
                await self._match(handle, e)
            await self._send(handle, queued + self._new_for(uid, events))
        except OffboardedUserError:
            self._hold(events, queued + active, POLICY_CHECK_S)
        except Exception as exc:  # noqa: BLE001 — spawn or transport failure
            log.info("worker of user %s unavailable: %s", uid, type(exc).__name__)
            for e in events:
                self._store.postpone_event(e["id"], backoff(e["attempts"]))
            for d in queued:
                self._store.update(d["id"], state="blocked", block_key=f"worker:{uid}",
                                   error_code="worker_unavailable", attempts=d["attempts"] + 1,
                                   delay_s=backoff(d["attempts"]))
            for d in active:
                self._store.update(d["id"], delay_s=RUNNING_CHECK_S)

    def _hold(self, events: list[dict[str, Any]], deliveries: list[dict[str, Any]], delay_s: float) -> None:
        for e in events:
            self._store.postpone_event(e["id"], delay_s)
        for d in deliveries:
            self._store.update(d["id"], delay_s=delay_s)

    def _new_for(self, uid: str, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        fresh = {e["id"] for e in events}
        return [d for d in self._store.due_deliveries(("pending",))
                if d["user_id"] == uid and d["event_id"] in fresh]

    async def _call(self, handle: Any, method: str, path: str, **kw: Any) -> Any:
        # a transport error propagates (everything of this user waits); an error status
        # concerns only the item asked about, so one bad event never holds the others
        return await handle.client.request(method, path, timeout=15.0, **kw)

    async def _match(self, handle: Any, e: dict[str, Any]) -> None:
        resp = await self._call(handle, "POST", "/internal/events/match",
                                json={"source": e["source"], "event": e["event"], "payload": e["payload"]})
        if resp.status_code == 200:
            self._store.set_matched(e["id"], e["user_id"], list(resp.json()["workflows"]))
        elif resp.status_code in (413, 422):  # it will never be accepted
            log.warning("event %s of source %s dropped: the worker answered %s", e["id"], e["source"],
                        resp.status_code)
            self._store.set_matched(e["id"], e["user_id"], [])
        else:
            self._store.postpone_event(e["id"], backoff(e["attempts"], 30.0))

    async def _send(self, handle: Any, deliveries: list[dict[str, Any]]) -> None:
        limited: set[str] = set()
        for d in deliveries:
            wid = d["workflow_id"]
            if wid in limited:  # keep arrival order, and do not ask 100 times
                self._store.update(d["id"], state="blocked", block_key=f"rate:{wid}",
                                   error_code="rate_limited", delay_s=RATE_WAIT_S)
                continue
            resp = await self._call(handle, "POST", "/internal/events/deliveries", json={
                "delivery_id": d["id"], "workflow_id": wid, "source": d["source"], "event": d["event"],
                "payload": d["payload"]})
            if resp.status_code >= 500:
                self._store.update(d["id"], state="blocked", block_key=f"worker:{d['user_id']}",
                                   error_code=f"http_{resp.status_code}", attempts=d["attempts"] + 1,
                                   delay_s=backoff(d["attempts"]))
                continue
            if resp.status_code != 200:
                self._store.update(d["id"], state="failed", error_code=f"http_{resp.status_code}")
                continue
            got = resp.json()
            if got.get("state") == "blocked":
                key = str(got.get("block_key") or "")
                if key.startswith("rate:"):
                    limited.add(wid)
                    delay = RATE_WAIT_S
                else:
                    delay = backoff(d["attempts"], 60.0, 3600.0)
                self._store.update(d["id"], state="blocked", block_key=key, error_code=got.get("error_code"),
                                   attempts=d["attempts"] + 1, delay_s=delay)
            else:
                self._record(handle, d, got)

    async def _check(self, handle: Any, d: dict[str, Any]) -> None:
        resp = await self._call(handle, "GET", f"/internal/events/deliveries/{d['id']}")
        if resp.status_code == 404:  # the worker has no run for it: send it again (deduped there)
            self._store.update(d["id"], state="pending", run_id=None)
        elif resp.status_code == 200:
            self._record(handle, d, resp.json())
        else:
            self._store.update(d["id"], delay_s=WAITING_CHECK_S)

    def _record(self, handle: Any, d: dict[str, Any], got: dict[str, Any]) -> None:
        state = str(got.get("state"))
        delay = {"running": RUNNING_CHECK_S, "waiting": WAITING_CHECK_S}.get(state, 0.0)
        if state == "running":
            self._supervisor.touch(handle)  # never evict a worker in the middle of a run
        if state == "failed":
            log.warning("workflow %s of user %s failed (delivery %s, %s)", d["workflow_id"], d["user_id"],
                        d["id"], got.get("error_code"))
        self._store.update(d["id"], state=state, run_id=got.get("run_id"), block_key=None,
                           error_code=got.get("error_code"), error=got.get("error"), delay_s=delay)
