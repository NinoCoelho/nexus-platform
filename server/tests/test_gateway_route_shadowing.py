# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Rotas do gateway têm prioridade sobre o proxy `/api/{path}` para o motor.

Uma rota do gateway que casa com uma rota do motor a torna inalcançável. Este
teste trava os casos conhecidos: a edição de conteúdo de skill do motor
(`GET/PUT /api/skills/{name}`) precisa cair no proxy.
"""

from __future__ import annotations

from pathlib import Path

from conftest import make_config
from nexus_platform_server.app import create_app


def test_engine_skill_edit_is_not_shadowed(tmp_path: Path) -> None:
    paths = create_app(make_config(tmp_path)).openapi()["paths"]
    assert "/api/{path}" in paths  # o catch-all do proxy
    assert "/api/skills/{name}" not in paths
    # o toggle do gateway continua existindo, em /enabled
    assert "put" in paths["/api/skills/{name}/enabled"]
