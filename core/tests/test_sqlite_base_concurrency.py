"""LockedConnection: execute(...).fetchone() must be safe across threads.

Regression for the flaky test_approve_via_ui_releases: ApprovalStore.get()
returned None for an existing row when another thread used the same connection.
"""

from __future__ import annotations

import threading
import time

from platform_core.sqlite_base import connect_locked


def test_concurrent_reads_and_writes_never_lose_the_row(tmp_path):
    db = connect_locked(tmp_path / "t.db")
    db.execute("CREATE TABLE t (k TEXT PRIMARY KEY, v INTEGER)")
    db.execute("INSERT INTO t VALUES ('x', 0)")
    db.commit()
    stop = threading.Event()
    errors: list[str] = []

    def reader():
        while not stop.is_set():
            try:
                if db.execute("SELECT v FROM t WHERE k=?", ("x",)).fetchone() is None:
                    errors.append("row vanished")
                if not db.execute("SELECT v FROM t").fetchall():
                    errors.append("fetchall empty")
                if [r for r in db.execute("SELECT v FROM t")] == []:
                    errors.append("iteration empty")
            except Exception as e:  # noqa: BLE001 — the test reports any failure
                errors.append(repr(e))

    def writer():
        n = 0
        while not stop.is_set():
            n += 1
            db.execute("UPDATE t SET v=? WHERE k='x'", (n,))
            db.commit()

    threads = [threading.Thread(target=reader) for _ in range(4)] + [threading.Thread(target=writer)]
    for t in threads:
        t.start()
    time.sleep(1.5)
    stop.set()
    for t in threads:
        t.join()
    assert errors == [], errors[:3]


def test_a_read_is_a_snapshot_and_the_cursor_still_behaves(tmp_path):
    db = connect_locked(tmp_path / "t.db")
    db.execute("CREATE TABLE t (v INTEGER)")
    db.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5)])
    cur = db.execute("SELECT v FROM t ORDER BY v")
    db.execute("DELETE FROM t")  # after the read: must not reach it
    assert cur.fetchone() == (0,)
    assert cur.fetchmany(2) == [(1,), (2,)]
    assert list(cur) == [(3,), (4,)]
    assert cur.fetchone() is None and cur.fetchall() == []
    assert db.execute("INSERT INTO t VALUES (9) RETURNING v").fetchone() == (9,)
    assert db.execute("UPDATE t SET v = 1").rowcount == 1
