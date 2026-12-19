# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Every bundled heartbeat driver must register and avoid relative imports.

loom loads each ``driver.py`` as a standalone module (no parent package), so a
relative import makes the driver silently vanish from the registry — this is
how ``dream_trigger`` never ran.
"""

import re
import tempfile
from pathlib import Path

from loom.heartbeat import HeartbeatRegistry

from platform_core.heartbeat_drivers import DRIVERS_DIR


def test_all_bundled_drivers_register():
    reg = HeartbeatRegistry(
        heartbeats_dir=Path(tempfile.mkdtemp()), additional_dirs=[DRIVERS_DIR]
    )
    reg.scan()
    expected = {p.parent.name for p in DRIVERS_DIR.rglob("HEARTBEAT.md")}
    assert expected, "no bundled drivers found"
    assert {r.id for r in reg.list()} == expected


def test_drivers_use_absolute_imports():
    for driver in DRIVERS_DIR.rglob("driver.py"):
        text = driver.read_text(encoding="utf-8")
        assert not re.search(r"^\s*from \.+\w*\s+import", text, re.M), driver
