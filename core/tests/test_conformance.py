"""Portão de conformidade do core (invariantes nº 13 e 14).

Varre TODO o fonte de `platform_core` procurando padrões proibidos:
- `Path.home()` — home é parâmetro, nunca resolvido
- literal `.nexus` que não seja `.nexus-platform` — raiz de estado única
- `import nexus` / `from nexus` — o core não depende do pacote nexus
- superfícies local-first (pair/ext/chrome-install/panel) — não existem aqui

Falhar o teste = o core deixou de estar conforme. Nunca "consertar" o teste.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

CORE_SRC = Path(__file__).resolve().parents[1] / "src" / "platform_core"

FORBIDDEN = [
    (re.compile(r"Path\.home\(\)"), "Path.home() — home é parâmetro (inv. 13)"),
    (re.compile(r"\.nexus(?!-platform)"), "literal `.nexus` — raiz é `.nexus-platform` (inv. 13)"),
    (re.compile(r"^\s*(from|import)\s+nexus\b", re.MULTILINE), "import do pacote nexus no core"),
    (re.compile(r"chrome_install|nexuspair|/ext\b|/pair\b"), "superfície local-first (inv. 14)"),
]


def _code_without_docstrings(path: Path) -> str:
    """Fonte com docstrings removidas — documentação documenta, código é escaneado."""
    src = path.read_text(encoding="utf-8")
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)
    drop: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    for n in range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1):
                        drop.add(n)
    return "".join(line for i, line in enumerate(lines, 1) if i not in drop)


def test_core_source_is_conformant() -> None:
    violations: list[str] = []
    files = sorted(CORE_SRC.rglob("*.py"))
    assert files, "core sem fonte?"
    for f in files:
        text = _code_without_docstrings(f)
        for pattern, why in FORBIDDEN:
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                violations.append(f"{f.relative_to(CORE_SRC.parent.parent)}:{line} — {why}")
    assert not violations, "conformidade violada:\n" + "\n".join(violations)


def test_state_dir_uses_platform_root(tmp_path: Path) -> None:
    from platform_core import session_db_path, state_dir

    assert state_dir(tmp_path) == tmp_path / ".nexus-platform"
    assert session_db_path(tmp_path) == tmp_path / ".nexus-platform" / "sessions.sqlite"


def test_session_store_requires_explicit_db_path() -> None:
    from platform_core.sessions import SessionStore

    with pytest.raises(TypeError):
        SessionStore()  # type: ignore[call-arg] — db_path é obrigatório (inv. 13)
