# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Guard (onda F): mensagens de erro/tool que saem do gateway e do worker são
inglês normalizado (o `code` estável ou o `t()` do core é que localiza).

Strings acentuadas ficam permitidas só onde o português é DADO e não mensagem:
heurísticas de idioma (regex/palavras-chave) e rótulos pt-BR mantidos por
compatibilidade.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ACCENT = re.compile("[ãõçáéíóúâêôÁÉÍÓÚÃÕÇ]")
CHECKED = [
    "server/src/nexus_platform_server/" + n
    for n in (
        "relay.py", "socket_dispatch.py", "terminal_dispatch.py", "terminal_sandbox.py",
        "routes_extension.py", "proxy.py", "routes_satellite_app.py", "routes_admin.py",
        "oidc.py", "graph.py", "dns_wire.py", "egress_proxy.py", "icmp_ping.py", "homes.py",
    )
] + [
    "worker/src/nexus_platform_worker/bridge.py",
    "core/src/platform_core/agent/loop/repeat_guard.py",
    "core/src/platform_core/tools/http_call.py",
]


def _accented_messages(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and n.body and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }
    return [
        f"{path.name}:{n.lineno}: {n.value[:60]!r}"
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
        and id(n) not in docstrings and ACCENT.search(n.value)
        and "%s" not in n.value  # formato de log (logs ficam em pt)
    ]


def test_no_portuguese_messages_in_user_facing_modules() -> None:
    bad: list[str] = []
    for rel in CHECKED:
        bad += _accented_messages(ROOT / rel)
    assert not bad, "mensagem em português sem passar por code/t():\n" + "\n".join(bad)


def test_relay_errors_keep_stable_codes() -> None:
    from nexus_platform_server import relay

    src = (Path(relay.__file__)).read_text(encoding="utf-8")
    for code in ("invalid_request", "credential_denied", "terminal_jobs_not_enabled",
                 "socket_not_enabled", "timeout", "device_offline"):
        assert f'"{code}"' in src, code
