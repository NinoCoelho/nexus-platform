# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Regra inviolável (Nino): o nexus-platform NUNCA usa a pasta `.nexus`.

Nem ``~/.nexus``, nem ``<home>/.nexus``, nem ``Path.home() / ".nexus"`` — só
``.nexus-platform``. Este guarda varre o CÓDIGO RUNTIME dos pacotes
(``core/src``, ``server/src``, ``worker/src``, ``web/src``, ``admin/src``,
``core/skills``, ``scripts``, ``chrome``) e FALHA se qualquer referência de
caminho ``.nexus`` que não seja ``.nexus-platform`` aparecer.

Regras da varredura:
- ``.nexus`` seguido de ``-platform`` passa (é o caminho certo).
- ``.nexus`` seguido de [_a-zA-Z0-9-] passa — são identificadores, não
  caminhos: módulo ``nexus_kb``, chave de storage ``nexusPort``, prefixo de
  temp ``.nexus_tmp_`` (arquivo pontual, não o diretório).
- Allowlist explícita, com justificativa, só para texto que NÃO executa.

Lançado depois do commit 592e040, cujo módulo de seed lia/migrava
``<home>/.nexus/skills`` — a migração foi removida inteira e o seed passou a
vir exclusivamente de ``core/skills`` para ``.nexus-platform``.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

# Pacotes runtime + artefatos que rodam na máquina do usuário.
_SCAN_DIRS = (
    "core/src",
    "server/src",
    "worker/src",
    "web/src",
    "admin/src",
    "satellite",
    "core/skills",
    "scripts",
    "chrome",
)
_SCAN_SUFFIXES = {".py", ".md", ".ts", ".tsx", ".js", ".mjs", ".rs", ".sh", ".toml", ".json"}

# `.nexus` NÃO seguido de continuação de identificador e NÃO seguido de
# "-platform" = caminho de filesystem legado.
_VIOLATION = re.compile(r"\.nexus(?![a-zA-Z0-9_-])")

# Texto que não executa, justificado caso a caso (a regra é caminhos de
# filesystem; documentação copiada do blueprint nexus não é runtime).
_ALLOWLIST = {
    # README copiado do blueprint nexus descrevendo o produto original.
    "core/src/platform_core/routing/README.md",
    # Docstring que DECLARA a própria regra (precisa citar o proibido).
    "server/src/nexus_platform_server/seed_skills.py",
    # Teste-guarda: cita o proibido para proibi-lo.
    "core/tests/test_home_dir_rule.py",
}


def test_no_legacy_nexus_dir_in_runtime_code() -> None:
    offenders: list[str] = []
    for scan_dir in _SCAN_DIRS:
        root = _REPO / scan_dir
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix not in _SCAN_SUFFIXES:
                continue
            rel = path.relative_to(_REPO).as_posix()
            if "__pycache__" in rel or "node_modules" in rel or "/vendor/" in rel:
                continue
            if rel in _ALLOWLIST:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if _VIOLATION.search(line):
                    offenders.append(f"{rel}:{lineno}: {line.strip()[:120]}")
    assert not offenders, (
        "REGRA VIOLADA: código runtime referencia a pasta '.nexus' "
        "(só '.nexus-platform' é permitido):\n" + "\n".join(offenders[:40])
    )


def test_platform_core_default_is_nexus_platform() -> None:
    """O SKILLS_DIR do platform_core nasce apontando para .nexus-platform."""
    import inspect

    from platform_core import config as core_config

    src = inspect.getsource(core_config)
    assert "~/.nexus-platform/skills" in src
    assert not re.search(r"~/.nexus(?![a-zA-Z0-9_-])", src)
