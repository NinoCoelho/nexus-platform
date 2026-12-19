# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Core conformance gate — RATCHET MODE (invariants 13/14).

`platform_core` carries the transitional LEGACY ENGINE (tree inherited from
nexus, root already rewritten to `.nexus-platform`). Inherited violations are
frozen in `conformance_baseline.json` — the test fails if:
  (a) any NEW file violates,
  (b) any file exceeds its own frozen count.
The burn-down (extraction/refactor per subsystem) MAY ONLY SHRINK the baseline;
a removed entry is permanent progress. New code (outside the baseline) has
ZERO tolerance.
"""

from __future__ import annotations

import json
import re
from pathlib import Path


CORE_SRC = Path(__file__).resolve().parents[1] / "src" / "platform_core"
BASELINE = Path(__file__).resolve().parents[1] / "tests" / "conformance_baseline.json"

PATTERNS = [
    (re.compile(r"Path\.home\(\)"), "path_home"),
    (re.compile(r"\.nexus(?!-platform)"), "nexus_root_literal"),
    (re.compile(r"^\s*(from|import)\s+nexus\b", re.MULTILINE), "nexus_import"),
    (re.compile(r"chrome_install|nexuspair|nexus_tunnel|/pair\b(?!\?)|\"/ext\""), "local_first_surface"),
]


def _scan() -> dict[str, dict[str, int]]:
    """Scan the CODE (docstrings removed via AST — documentation documents)."""
    import ast

    current: dict[str, dict[str, int]] = {}
    for f in sorted(CORE_SRC.rglob("*.py")):
        src = f.read_text(encoding="utf-8")
        lines = src.splitlines(keepends=True)
        drop: set[int] = set()
        try:
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    body = node.body
                    if (
                        body
                        and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)
                    ):
                        for n in range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1):
                            drop.add(n)
        except SyntaxError:
            pass
        text = "".join(line for i, line in enumerate(lines, 1) if i not in drop)
        rel = str(f.relative_to(CORE_SRC))
        counts: dict[str, int] = {}
        for pattern, key in PATTERNS:
            n = len(pattern.findall(text))
            if n:
                counts[key] = n
        if counts:
            current[rel] = counts
    return current


def test_conformance_ratchet() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    current = _scan()
    problems: list[str] = []

    for f, counts in current.items():
        base = baseline.get(f)
        if base is None:
            problems.append(f"NEW FILE with violations (add only if inherited): {f} → {counts}")
            continue
        for key, n in counts.items():
            allowed = base.get(key, 0)
            if n > allowed:
                problems.append(f"REGREDIU: {f} [{key}] {allowed} → {n}")

    for f in baseline:
        if f not in current:
            problems.append(
                f"PROGRESS not recorded: {f} left the baseline — remove the entry from the JSON ✅"
            )

    assert not problems, "ratchet de conformidade:\n" + "\n".join(problems)


def test_new_modules_are_clean() -> None:
    """NEW core modules (outside the inheritance) have zero tolerance."""
    clean_roots = ["sessions/", "events.py", "llm_types.py", "form_schema.py", "paths.py", "message_display.py"]
    import ast

    for f in CORE_SRC.rglob("*.py"):
        rel = str(f.relative_to(CORE_SRC))
        if not any(rel.startswith(root) for root in clean_roots):
            continue
        src = f.read_text(encoding="utf-8")
        lines = src.splitlines(keepends=True)
        drop: set[int] = set()
        try:
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    body = node.body
                    if (
                        body
                        and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)
                    ):
                        for n in range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1):
                            drop.add(n)
        except SyntaxError:
            pass
        text = "".join(line for i, line in enumerate(lines, 1) if i not in drop)
        for pattern, key in PATTERNS:
            assert not pattern.search(text), f"{rel} violates {key} — new module has zero tolerance"
