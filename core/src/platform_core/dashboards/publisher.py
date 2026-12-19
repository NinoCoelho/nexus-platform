# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""DashboardPublisher: keeps the gateway's copy of a dashboard fresh.

Rebuilds the snapshot and hands it to an injected ``SnapshotSink`` when:
* the service reports a persisted change (save/set_data/add/update/remove
  widget, access change, new slug, delete) on a dashboard with access != private;
* ``publish``/``unpublish`` are called explicitly;
* a ``vault.indexed`` event touches a file some widget references (or the
  dashboard's own YAML), debounced per dashboard;
* optionally every ``refresh_interval`` seconds;
* by a single scheduler (``tick``, every ``tick_seconds``) for dashboards whose
  ``refresh`` / widget ``config.refresh`` ask for time-based recompute (data that
  changes without a vault event: "today" calendars, synced sources, date-relative
  queries). Due dashboards are recomputed one at a time; the snapshot dedupe keeps
  identical data from being pushed and ``updated_at`` only moves when data changed;
* on demand through ``refresh_now`` (rate limited per dashboard).

Identical consecutive snapshots are not re-sent, but only after a *successful*
push. Sinks never raise: they return a ``SinkResult``. A retryable failure
(5xx/network) is retried by the periodic refresh with bounded backoff (or on the
next event); a non-retryable one (4xx) is not re-sent until the snapshot changes
or ``publish`` is called again. The last outcome per dashboard is exposed by
``publish_status``. The default sink is a no-op.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from .approvals import is_held
from .model import Dashboard, DashboardError
from .service import DASHBOARD_DIR, DashboardService
from .snapshot import build_snapshot

log = logging.getLogger(__name__)

DEBOUNCE_SECONDS = 0.3
RETRY_BASE_SECONDS = 30.0
RETRY_MAX_SECONDS = 600.0
TICK_SECONDS = 15.0
REFRESH_NOW_MIN_GAP = 5.0
MAX_JITTER_SECONDS = 5.0


class RefreshRateLimited(Exception):
    """``refresh_now`` called again too soon for the same dashboard."""

    def __init__(self, retry_after: float) -> None:
        self.retry_after = max(1, int(retry_after + 0.999))
        super().__init__(f"atualização muito frequente: tente de novo em {self.retry_after} s")


@dataclass(frozen=True)
class SinkResult:
    ok: bool = True
    status: int | None = None  # HTTP status when there was a response
    code: str | None = None  # gateway error code (feature_disabled, slug_taken, ...)
    message: str = ""
    retryable: bool = False  # 5xx / network: worth trying again later
    url: str | None = None
    version: int | None = None


class PublishFailed(Exception):
    """The sink refused or could not deliver an explicit publish/unpublish."""

    def __init__(self, result: SinkResult) -> None:
        super().__init__(result.code or "publish_failed")
        self.result = result


class SnapshotSink(Protocol):
    async def push(self, snapshot: dict[str, Any]) -> SinkResult: ...

    async def unpublish(self, slug: str) -> SinkResult: ...


class NullSink:
    async def push(self, snapshot: dict[str, Any]) -> SinkResult:
        return SinkResult()

    async def unpublish(self, slug: str) -> SinkResult:
        return SinkResult()


def referenced_paths(d: Dashboard) -> set[str]:
    """Vault files whose change can alter a widget's data."""
    from .widgets import vault_rel

    out: set[str] = set()
    for w in d.widgets:
        src = w.source
        if isinstance(src, str):
            out.add(vault_rel(src))
        elif isinstance(src, dict):
            out.update(vault_rel(t) for t in src.get("tables") or [] if isinstance(t, str))
    return out


class DashboardPublisher:
    def __init__(
        self,
        service: DashboardService,
        sink: SnapshotSink | None = None,
        *,
        debounce: float = DEBOUNCE_SECONDS,
        refresh_interval: float | None = None,
        retry_base: float = RETRY_BASE_SECONDS,
        retry_max: float = RETRY_MAX_SECONDS,
        tick_seconds: float = TICK_SECONDS,
        refresh_now_gap: float = REFRESH_NOW_MIN_GAP,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service = service
        self.sink: SnapshotSink = sink or NullSink()
        self.debounce = debounce
        self.refresh_interval = refresh_interval
        self._loop: asyncio.AbstractEventLoop | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._bg: set[asyncio.Task[Any]] = set()
        self._timers: dict[str, asyncio.Task[Any]] = {}
        self._sources: dict[str, set[str]] = {}  # dashboard id -> referenced vault paths
        self._last: dict[str, str] = {}  # slug -> last pushed snapshot (json)
        self.retry_base = retry_base
        self.tick_seconds = tick_seconds
        self.refresh_now_gap = refresh_now_gap
        self._clock = clock  # injectable: scheduler/backoff/rate limit never sleep in tests
        self._last_run: dict[str, float] = {}  # dashboard id -> clock() of last timed recompute
        self._jitter: dict[str, float] = {}  # dashboard id -> fixed small offset (de-sync)
        self._manual: dict[str, float] = {}  # dashboard id -> clock() of last refresh_now
        self.retry_max = retry_max
        self._dead: dict[str, str] = {}  # slug -> snapshot the gateway refused (4xx)
        self._status: dict[str, dict[str, Any]] = {}  # dashboard id -> last publish outcome
        self._retry: dict[str, tuple[int, float]] = {}  # dashboard id -> (attempts, not-before)
        self._unpub_retry: set[str] = set()  # slugs whose unpublish failed retryably
        self._suppress = 0
        self._queue: asyncio.Queue[dict[str, Any]] | None = None
        service.add_listener(self._on_change)

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        from ..server import event_bus

        self._loop = asyncio.get_running_loop()
        self.reindex()
        self._queue = event_bus.subscribe()
        self.spawn(self._consume(), background=True)
        if self.refresh_interval:
            self.spawn(self._periodic(), background=True)
        if self.tick_seconds:
            self.spawn(self._scheduler(), background=True)

    async def stop(self) -> None:
        from ..server import event_bus

        if self._queue is not None:
            event_bus.unsubscribe(self._queue)
            self._queue = None
        for t in [*self._timers.values(), *self._tasks]:
            t.cancel()
        self._timers.clear()
        self._tasks.clear()

    async def drain(self) -> None:
        """Wait for in-flight pushes (not debounce timers or the background loops)."""
        pending = [t for t in self._tasks if t not in self._bg]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def spawn(
        self, coro: Coroutine[Any, Any, Any], *,
        loop: asyncio.AbstractEventLoop | None = None, background: bool = False,
    ) -> None:
        t = (loop or self._loop or asyncio.get_running_loop()).create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        if background:
            self._bg.add(t)
            t.add_done_callback(self._bg.discard)

    # -- explicit API --------------------------------------------------------

    async def publish(self, did: str) -> dict[str, Any]:
        """Force a push. Raises ``PublishFailed`` if the sink did not accept it."""
        d, pending = self.service.effective(self.service.get(did))  # fresh YAML read
        if is_held(d.access.mode, pending):
            raise DashboardError([f"aprovação pendente ({pending['reason']}): aprove pela tela Publicar"])
        if d.access.mode == "private":
            hint = f" (aprovação pendente: {pending['reason']})" if pending else ""
            raise DashboardError([f"dashboard é private: defina access (public/restricted) antes de publicar{hint}"])
        snap, res = await self._push(d, force=True)
        if res is not None and not res.ok:
            raise PublishFailed(res)
        return snap

    async def unpublish(self, did: str) -> Dashboard:
        """Stop serving: tell the sink, then make the dashboard private (slug kept).

        Raises ``PublishFailed`` (dashboard left untouched) if the sink failed.
        """
        d = self.service.get(did)
        res = await self._unpublish_slug(did, d.slug, queue_retry=False)
        if not res.ok:
            raise PublishFailed(res)
        self._last.pop(d.slug, None)
        self._suppress += 1
        try:
            return self.service.set_access(did, {"mode": "private", "groups": d.access.groups, "users": d.access.users})
        finally:
            self._suppress -= 1

    async def refresh_now(self, did: str) -> dict[str, Any]:
        """UI/agent "update now": recompute and push (the dedupe still skips identical data).

        Raises ``RefreshRateLimited`` (1 per ``refresh_now_gap`` s per dashboard) and
        ``DashboardError`` when the dashboard is not currently published.
        """
        d, pending = self.service.effective(self.service.get(did))
        if d.access.mode == "private" or is_held(d.access.mode, pending):
            raise DashboardError(["dashboard não está publicado (private ou aguardando aprovação)"])
        now = self._clock()
        last = self._manual.get(did)
        if last is not None and now - last < self.refresh_now_gap:
            raise RefreshRateLimited(self.refresh_now_gap - (now - last))
        self._manual[did] = now
        self._last_run[did] = now
        snap, res = await self._push(d)
        if res is not None and not res.ok:
            raise PublishFailed(res)
        return {"snapshot": snap, "pushed": res is not None}

    def publish_status(self, did: str) -> dict[str, Any]:
        """Last publish outcome: status ``ok``/``error`` (None if never attempted)."""
        st = self._status.get(did) or {}
        return {
            "status": st.get("status"),
            "last_error": st.get("last_error"),
            "last_error_code": st.get("last_error_code"),
            "last_error_at": st.get("last_error_at"),
            "retryable": st.get("retryable"),
            "published_at": st.get("published_at"),
            "url": st.get("url"),
            "version": st.get("version"),
            "pending_approval": self.service.pending_approval(did),
        }

    # -- internals -----------------------------------------------------------

    async def _call(self, coro: Coroutine[Any, Any, Any]) -> SinkResult:
        """Await a sink call; a misbehaving sink that raises counts as a retryable failure."""
        try:
            res = await coro
        except Exception as e:  # noqa: BLE001
            log.exception("dashboard sink raised")
            return SinkResult(False, code="sink_error", message=type(e).__name__, retryable=True)
        return res if isinstance(res, SinkResult) else SinkResult()

    def _record(self, did: str, res: SinkResult) -> None:
        st = self._status.setdefault(did, {})
        now = datetime.now(UTC).isoformat(timespec="seconds")
        if res.ok:
            st.update(status="ok", last_error=None, last_error_code=None, last_error_at=None,
                      retryable=None, published_at=now, url=res.url, version=res.version)
            self._retry.pop(did, None)
            return
        msg = f"{res.code or 'error'}: {res.message}" if res.message else (res.code or "error")
        st.update(status="error", last_error=msg, last_error_code=res.code, last_error_at=now,
                  retryable=res.retryable)
        if res.retryable:
            n = self._retry.get(did, (0, 0.0))[0] + 1
            delay = min(self.retry_base * 2 ** (n - 1), self.retry_max)
            self._retry[did] = (n, self._clock() + delay)
        else:
            self._retry.pop(did, None)

    async def _unpublish_slug(self, did: str, slug: str, *, queue_retry: bool = True) -> SinkResult:
        res = await self._call(self.sink.unpublish(slug))
        if res.ok:
            self._unpub_retry.discard(slug)
        else:
            self._record(did, res)
            if res.retryable and queue_retry:
                self._unpub_retry.add(slug)
        return res

    async def _push(self, d: Dashboard, *, force: bool = False) -> tuple[dict[str, Any], SinkResult | None]:
        """Returns (snapshot, result); result is None when nothing needed sending."""
        snap = await asyncio.to_thread(build_snapshot, d)
        self._sources[d.id] = referenced_paths(d)
        blob = json.dumps(snap, sort_keys=True, default=str)
        if not force and (self._last.get(d.slug) == blob or self._dead.get(d.slug) == blob):
            return snap, None
        res = await self._call(self.sink.push(snap))
        if res.ok:
            self._last[d.slug] = blob
            self._dead.pop(d.slug, None)
            self._unpub_retry.discard(d.slug)
        elif res.retryable:
            self._dead.pop(d.slug, None)
        else:
            self._dead[d.slug] = blob
        self._record(d.id, res)
        return snap, res

    async def _refresh(self, did: str, *, respect_backoff: bool = False) -> None:
        """Re-push ``did`` if it is currently published (access != private)."""
        try:
            d = self.service.get(did)
        except (FileNotFoundError, DashboardError):
            self._sources.pop(did, None)
            return
        self._sources[did] = referenced_paths(d)
        d, pend = self.service.effective(d)
        if d.access.mode == "private":
            return
        if is_held(d.access.mode, pend):
            return  # sources changed outside the UI: keep the last approved snapshot up
        pending = self._retry.get(did)
        if respect_backoff and pending and self._clock() < pending[1]:
            return
        try:
            await self._push(d)
        except Exception:  # noqa: BLE001 — a sink failure must not kill the publisher
            log.exception("dashboard push failed: %s", did)

    def _on_change(self, did: str, kind: str, slug: str | None) -> None:
        if self._suppress:
            return
        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return  # no loop: nothing to publish to
        try:
            running = asyncio.get_running_loop() is loop
        except RuntimeError:
            running = False
        if running:
            self.spawn(self._handle_change(did, kind, slug), loop=loop)
        else:  # called from a worker thread (agent tool): hop onto the loop
            loop.call_soon_threadsafe(
                lambda: self.spawn(self._handle_change(did, kind, slug), loop=loop)
            )

    async def _handle_change(self, did: str, kind: str, slug: str | None) -> None:
        try:
            if kind in ("deleted", "slug") and slug:
                self._last.pop(slug, None)
                self._dead.pop(slug, None)
                await self._unpublish_slug(did, slug)  # idempotent for never-published slugs
                if kind == "deleted":
                    self._sources.pop(did, None)
                    self._status.pop(did, None)
                    self._retry.pop(did, None)
                    self._last_run.pop(did, None)
                    self._manual.pop(did, None)
                    return
            if kind == "access":
                d, pend = self.service.effective(self.service.get(did))
                if d.access.mode == "private":
                    self._last.pop(d.slug, None)
                    self._dead.pop(d.slug, None)
                    self._retry.pop(did, None)
                    await self._unpublish_slug(did, d.slug)
                    return
                if is_held(d.access.mode, pend):
                    return
                await self._push(d, force=True)
                return
            await self._refresh(did)
        except Exception:  # noqa: BLE001
            log.exception("dashboard publisher failed: %s %s", did, kind)

    # -- vault events / periodic ----------------------------------------------

    def reindex(self) -> None:
        for item in self.service.list():
            if not item.get("valid"):
                continue
            try:
                self._sources[item["id"]] = referenced_paths(self.service.get(item["id"]))
            except (FileNotFoundError, DashboardError):
                continue

    async def _consume(self) -> None:
        assert self._queue is not None
        q = self._queue
        while True:
            self.handle_event(await q.get())

    def handle_event(self, event: dict[str, Any]) -> None:
        """React to an event-bus event; only ``vault.indexed`` matters."""
        if event.get("type") != "vault.indexed":
            return
        path = str(event.get("path") or "")
        if not path:
            return
        own = path.startswith(f"{DASHBOARD_DIR}/") and path.endswith(".yaml")
        for did, paths in list(self._sources.items()):
            if path in paths:
                self._debounce(did)
        if own:
            did = path[len(DASHBOARD_DIR) + 1 : -len(".yaml")]
            if did not in self._sources:
                self._sources[did] = set()
            self._debounce(did)

    def _debounce(self, did: str) -> None:
        loop = self._loop or asyncio.get_running_loop()
        old = self._timers.pop(did, None)
        if old is not None:
            old.cancel()
        self._timers[did] = loop.create_task(self._after_delay(did))

    async def _after_delay(self, did: str) -> None:
        await asyncio.sleep(self.debounce)
        self._timers.pop(did, None)
        await self._refresh(did)

    async def tick(self) -> int:
        """One scheduler pass: recompute (sequentially) every published dashboard that is due.

        Private/held/invalid dashboards and ones with nothing to refresh by time cost no
        recompute. Returns how many were recomputed.
        """
        ran = 0
        for item in self.service.list():
            did = item["id"]
            if not item.get("valid") or item.get("effective_access") == "private":
                self._last_run.pop(did, None)
                continue
            try:
                d, pend = self.service.effective(self.service.get(did))
            except (FileNotFoundError, DashboardError):
                continue
            interval = d.refresh_interval()
            if interval is None or d.access.mode == "private" or is_held(d.access.mode, pend):
                self._last_run.pop(did, None)
                continue
            now = self._clock()
            jitter = self._jitter.setdefault(did, random.uniform(0, min(MAX_JITTER_SECONDS, interval * 0.1)))
            last = self._last_run.setdefault(did, now)
            if now - last < interval + jitter:
                continue
            self._last_run[did] = now
            await self._refresh(did, respect_backoff=True)
            ran += 1
        return ran

    async def _scheduler(self) -> None:
        while True:
            await asyncio.sleep(self.tick_seconds)
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 — the scheduler must outlive any single failure
                log.exception("dashboard scheduler tick failed")

    async def _periodic(self) -> None:
        assert self.refresh_interval
        while True:
            await asyncio.sleep(self.refresh_interval)
            for slug in list(self._unpub_retry):
                self._unpub_retry.discard(slug)
                res = await self._call(self.sink.unpublish(slug))
                if not res.ok and res.retryable:
                    self._unpub_retry.add(slug)
            for item in self.service.list():
                if item.get("valid") and item.get("effective_access") != "private":
                    await self._refresh(item["id"], respect_backoff=True)


__all__ = ["DashboardPublisher", "NullSink", "PublishFailed", "SinkResult", "SnapshotSink", "referenced_paths", "DEBOUNCE_SECONDS", "RefreshRateLimited"]
