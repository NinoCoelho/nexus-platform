# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared SQLite connections are serialised by a re-entrant lock."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from platform_core.alarm_store import AlarmStore
from platform_core.heartbeat_log import HeartbeatLogStore
from platform_core.sqlite_base import SqliteStore


def _blocked_while_locked(db, fn) -> bool:
    started = threading.Event()
    done = threading.Event()

    def run():
        started.set()
        fn()
        done.set()

    with db.lock:
        t = threading.Thread(target=run)
        t.start()
        started.wait(2)
        blocked = not done.wait(0.3)
    t.join(5)
    return blocked


def test_base_connection_has_lock_and_blocks_other_threads(tmp_path):
    class S(SqliteStore):
        _SCHEMA = "CREATE TABLE IF NOT EXISTS t (x INTEGER)"

    s = S(tmp_path / "a.db")
    assert _blocked_while_locked(s._db, lambda: s._db.execute("SELECT 1"))
    assert _blocked_while_locked(s._db, lambda: s._db.commit())


def test_heartbeat_log_uses_lock(tmp_path):
    s = HeartbeatLogStore(tmp_path / "h.db")
    assert _blocked_while_locked(s._db, lambda: s._db.execute("SELECT 1"))


def test_workflow_upsert_is_atomic_under_threads(tmp_path):
    from platform_core.workflows.store import WorkflowStore

    st = WorkflowStore(tmp_path / "w.db")
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: st.set_enabled(f"wf{i % 3}", bool(i % 2)), range(200)))
    assert st.get_state("wf0")["enabled"] in (True, False)
