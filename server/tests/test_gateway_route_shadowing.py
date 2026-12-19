# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway routes take priority over the `/api/{path}` proxy for the engine.

A gateway route that matches an engine route makes it unreachable. This
test pins the known cases: the engine's skill content editing
(`GET/PUT /api/skills/{name}`) must fall through to the proxy.
"""

from __future__ import annotations

from pathlib import Path

from conftest import make_config
from nexus_platform_server.app import create_app


def test_engine_skill_edit_is_not_shadowed(tmp_path: Path) -> None:
    paths = create_app(make_config(tmp_path)).openapi()["paths"]
    assert "/api/{path}" in paths  # the proxy catch-all
    assert "/api/skills/{name}" not in paths
    # the gateway toggle still exists, at /enabled
    assert "put" in paths["/api/skills/{name}/enabled"]
