# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``python -m nexus_platform_server.events``: the event producer as its own process.

Polls the connectors, fires cron triggers and, with ``NEXUS_EVENTS_HTTP=host:port``, receives
workflow webhooks, all into ``events.db``, so events keep being collected while the gateway is
down or being updated. It never wakes a worker.

It must never write into a home that a restore is swapping: it holds the home lock only
during a pass, and exits (the service manager restarts it) once a restore was requested
or the databases were replaced."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Iterator
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from ..auth import AuthService
from ..backup.boot import restore_pending
from ..backup.errors import BackupError
from ..backup.restore import gateway_lock
from ..config import PlatformConfig
from ..db import PlatformStore
from ..enterprise import Enterprise
from ..google_poller import GooglePoller
from ..m365_poller import M365Poller
from .cron import CronProducer
from .ingress import router as ingress_router
from .producer import producer
from .store import EventStore
from .turns import Turn, try_lock

log = logging.getLogger("nexus_platform_server.events")
WATCH_S = 1.0


class Home:
    """Watches that the home this process opened is still the one on disk."""

    def __init__(self, config: PlatformConfig) -> None:
        self.path = Path(config.data_dir)
        self._db = Path(config.db_path)
        self._inode = self._db.stat().st_ino
        self.stale = asyncio.Event()

    def check(self) -> bool:
        try:
            replaced = self._db.stat().st_ino != self._inode
        except OSError:
            replaced = True
        if replaced or restore_pending(self.path):
            self.stale.set()
        return not self.stale.is_set()

    @contextlib.contextmanager
    def turn(self) -> Iterator[bool]:
        if not self.check():
            yield False
            return
        lock = gateway_lock(self.path, exclusive=False)
        try:
            lock.__enter__()
        except BackupError:  # a restore holds the home
            yield False
            return
        try:
            yield True
        finally:
            lock.__exit__(None, None, None)


async def run(config: PlatformConfig, stop: asyncio.Event) -> None:
    home_path = Path(config.data_dir)
    while restore_pending(home_path) or not Path(config.db_path).exists():
        await asyncio.sleep(WATCH_S)  # the gateway creates and restores the databases
    held: list = []
    for name in ("m365", "google", "cron"):
        while (fh := try_lock(home_path, name)) is None:
            await asyncio.sleep(WATCH_S)  # the gateway is in the middle of a pass
        held.append(fh)
    try:
        home = Home(config)
        with home.turn():
            store = PlatformStore(config.db_path)
            enterprise = Enterprise(config, store, AuthService(config, store), serve=False)
            events = EventStore(home_path / "events.db")
        pollers = (
            M365Poller(enterprise, producer(events, "m365")),
            GooglePoller(enterprise, producer(events, "google")),
            CronProducer(events, store),
        )
        turn: Turn = home.turn
        tasks = [asyncio.create_task(p.run_forever(turn)) for p in pollers]
        if address := os.environ.get("NEXUS_EVENTS_HTTP", "").strip():
            tasks.append(asyncio.create_task(_listen(address, events, store, turn)))
        log.info("event producer running on %s", home_path)
        while not stop.is_set() and home.check():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=WATCH_S)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        for fh in held:
            fh.close()


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield  # this process handles SIGTERM itself


async def _listen(address: str, events: EventStore, store: PlatformStore, turn: Turn) -> None:
    host, _, port = address.rpartition(":")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(ingress_router(events, store, turn))
    server = _Server(uvicorn.Config(app, host=host.strip("[]") or "127.0.0.1", port=int(port),
                                    log_level="warning", lifespan="off",
                                    access_log=False))  # the URL is the secret
    try:
        await server.serve()
    finally:
        server.should_exit = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    async def serve() -> None:
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await run(PlatformConfig.load(), stop)

    asyncio.run(serve())


if __name__ == "__main__":
    main()
