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
from collections import deque
from collections.abc import Callable
from typing import Any

from ..backup.boot import schedulers_paused
from ..capabilities import flag_allowed
from ..supervisor import OffboardedUserError
from .store import TIMED, EventStore

log = logging.getLogger(__name__)

TICK_S = 2.0
PRUNE_EVERY_S = 3600.0
USERS_AT_ONCE = 8
RUNNING_CHECK_S = 3.0
WAITING_CHECK_S = 60.0  # a gate waits for a person
POLICY_CHECK_S = 300.0
RATE_WAIT_S = 10.0
RETRIES_PER_MINUTE = 20  # resumed runs do not count in the worker's own limit
PROBE_WAIT_S = 60.0
COLLECT_EVERY_S = 3.0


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
        self._retried: dict[tuple[str, str], deque[float]] = {}
        self._collected = float("-inf")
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
        if self._store.clock() - self._collected >= COLLECT_EVERY_S:
            self._collected = self._store.clock()
            await self.collect()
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

    async def collect(self) -> None:
        """From the workers already running (never starts one): their local events and what
        they need produced while stopped."""
        live = getattr(self._supervisor, "live", None)
        for uid, handle in live() if live else ():
            user = self._users.get_user(uid)
            if user is None or user.get("status") != "active":
                continue  # a handover worker of an offboarded account declares nothing
            try:
                resp = await self._call(handle, "GET", "/internal/events/outbox")
                if resp.status_code != 200:
                    continue
                got = resp.json()
                self._store.declare(uid, got.get("cron") or [], got.get("webhooks") or [])
                for e in got.get("events") or []:
                    body = {"data": e["payload"], "depth": e["depth"], "skip": e["skip"]}
                    self._store.put("local", uid, e["kind"], body, f"outbox:{e['seq']}:{e['created_at']}")
                if got.get("events"):
                    await self._call(handle, "POST", "/internal/events/outbox/ack",
                                     json={"seqs": [e["seq"] for e in got["events"]]})
            except Exception:  # noqa: BLE001 — collected again on the next pass
                log.info("could not collect from the worker of user %s", uid, exc_info=True)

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
            self._store.set_matched(e["id"], e["user_id"], list(resp.json()["workflows"]),
                                    missed=bool(e["payload"].get("missed_only")))
        elif resp.status_code in (413, 422):  # it will never be accepted
            log.warning("event %s of source %s dropped: the worker answered %s", e["id"], e["source"],
                        resp.status_code)
            self._store.set_matched(e["id"], e["user_id"], [])
        else:
            self._store.postpone_event(e["id"], backoff(e["attempts"], 30.0))

    async def _send(self, handle: Any, deliveries: list[dict[str, Any]]) -> None:
        limited: set[str] = set()
        probed: set[str] = set()
        busy = self._store.running_workflows(deliveries[0]["user_id"]) if deliveries else set()
        for d in deliveries:
            wid, key = d["workflow_id"], str(d["block_key"] or "")
            # A retry, single or in bulk, waits until its workflow is idle: a backlog released
            # at once would have dozens of runs writing to the same places. New events do not wait.
            if d["retried"] and wid in busy:
                self._store.update(d["id"], delay_s=RUNNING_CHECK_S)
                continue
            if key and not key.startswith(TIMED):
                if key in probed:  # one probe per block and pass; the rest follow if it works
                    self._store.update(d["id"], delay_s=PROBE_WAIT_S)
                    continue
                probed.add(key)
            if wid in limited:  # keep arrival order, and do not ask 100 times
                self._store.update(d["id"], state="blocked", block_key=f"rate:{wid}",
                                   error_code="rate_limited", delay_s=RATE_WAIT_S)
                continue
            if d["run_id"] and not d["fresh"] and not self._may_retry(d["user_id"], wid):
                self._store.update(d["id"], delay_s=RATE_WAIT_S)
                continue
            resp = await self._deliver(handle, d)
            if resp.status_code >= 500:
                self._store.update(d["id"], state="blocked", block_key=f"worker:{d['user_id']}",
                                   error_code=f"http_{resp.status_code}", attempts=d["attempts"] + 1,
                                   delay_s=backoff(d["attempts"]))
                continue
            if resp.status_code != 200:
                self._store.update(d["id"], state="failed", error_code=f"http_{resp.status_code}")
                continue
            got = resp.json()
            if got.get("state") == "blocked" and not got.get("run_id"):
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
                if got.get("state") == "running":
                    busy.add(wid)

    async def _deliver(self, handle: Any, d: dict[str, Any]) -> Any:
        """Resume the delivery's run when it has one, otherwise start it."""
        base = f"/internal/events/deliveries/{d['id']}"
        if d["fresh"]:
            (await self._call(handle, "DELETE", base)).raise_for_status()
            self._store.update(d["id"], fresh=0, run_id=None)
        elif d["run_id"]:
            resp = await self._call(handle, "POST", f"{base}/retry")
            if resp.status_code != 404:
                return resp
        return await self._call(handle, "POST", "/internal/events/deliveries", json={
            "delivery_id": d["id"], "workflow_id": d["workflow_id"], "source": d["source"],
            "event": d["event"], "payload": d["payload"]})

    def _may_retry(self, uid: str, wid: str) -> bool:
        now, sent = self._store.clock(), self._retried.setdefault((uid, wid), deque())
        while sent and now - sent[0] >= 60:
            sent.popleft()
        if len(sent) >= RETRIES_PER_MINUTE:
            return False
        sent.append(now)
        return True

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
        fields: dict[str, Any] = {"state": state, "run_id": got.get("run_id") or d["run_id"],
                                  "error_code": got.get("error_code"), "error": got.get("error")}
        if state == "blocked":  # the run itself hit a block
            fields |= {"block_key": got.get("block_key"), "attempts": d["attempts"] + 1}
            delay = backoff(d["attempts"], 60.0, 3600.0)
        elif state != "running":  # while running the key stays: a success releases the group
            fields["block_key"] = None
        self._store.update(d["id"], delay_s=delay, **fields)
        if state in ("ok", "waiting") and d["block_key"]:
            self._store.release_group(d["user_id"], d["block_key"])
