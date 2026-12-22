# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Import a widget from an app's folder dashboard (``<folder>/_data.md``) into a publishable dashboard.

The definition is copied (the app is never written). ``query_tables`` are relative
to the app folder there; here they must be vault-root paths, so the table paths
are prefixed and the SQL identifiers (derived from the path by the query engine)
are rewritten. When that cannot be done unambiguously we fail instead of guessing.
"""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

from .model import DashboardError

SIZES: dict[str, tuple[int, int]] = {"sm": (3, 2), "md": (6, 3), "lg": (12, 4)}
_TOKEN = re.compile(
    r"""(?P<str>'(?:[^']|'')*')|(?P<qid>"(?:[^"]|"")*")|(?P<cmt>--[^\n]*|/\*.*?\*/)"""
    r"""|(?P<word>[A-Za-z_][A-Za-z0-9_]*)|(?P<ws>\s+)|(?P<other>.)""",
    re.DOTALL,
)

_CLAUSE_KW = frozenset({"where", "group", "having", "order", "limit", "on", "union", "qualify", "window"})


def app_root(vault_root: Path, folder: Any) -> tuple[str, Path]:
    """Vault-relative folder + real dir; must stay inside the vault (``..``/symlinks rejected)."""
    from .. import vault

    rel = vault.normalize_rel(folder).strip("/") if isinstance(folder, str) else ""
    if not rel or "\0" in rel or ".." in rel.replace("\\", "/").split("/"):
        raise DashboardError([f"pasta do app inválida: {folder!r}"])
    root = Path(os.path.realpath(vault_root))
    try:
        # resolve_path also maps ``Shared/<name>/...`` onto the mounted shared folder
        real = Path(os.path.realpath(vault.resolve_path(rel)))
    except ValueError:
        raise DashboardError([f"pasta do app fora do vault: {folder!r}"]) from None
    if real == root or not _inside_allowed(root, real):
        raise DashboardError([f"pasta do app fora do vault: {folder!r}"])
    if not real.is_dir():
        raise FileNotFoundError(f"app folder not found: {rel}")
    return rel, real


def read_app_widgets(vault_root: Path, folder: Any) -> tuple[str, list[dict[str, Any]]]:
    from .. import vault_dashboard as vd

    rel, real = app_root(vault_root, folder)
    f = real / vd.DASHBOARD_FILENAME
    if not f.is_file() or root_escape(vault_root, f):
        return rel, []
    content = f.read_text(encoding="utf-8")
    if not vd.is_dashboard_file(content):
        return rel, []
    _, body = vd._extract_frontmatter(content)
    raw = vd._extract_dashboard_yaml(body).get("widgets")
    out = [n for w in (raw if isinstance(raw, list) else []) if (n := vd._normalize_widget(w)) is not None]
    out.sort(key=lambda w: w.get("order", 0))
    return rel, out


def _inside_allowed(root: Path, real: Path) -> bool:
    """Inside the vault or inside a shared folder mounted for this user."""
    from .. import shared_mounts

    bases = [root] + [Path(os.path.realpath(m["path"])) for m in shared_mounts.mounts().values()]
    return any(real == b or b in real.parents for b in bases)


def root_escape(vault_root: Path, p: Path) -> bool:
    root = Path(os.path.realpath(vault_root))
    return not _inside_allowed(root, Path(os.path.realpath(p)))


def _vault_file(vault_root: Path, rel: str) -> Path:
    """Real file for a vault path (``Shared/<name>/..`` -> its mount). A path that
    resolves outside is returned lexically so ``root_escape`` reports it."""
    from .. import vault

    try:
        return vault.resolve_path(rel)
    except ValueError:
        return vault_root / rel


TABLE_EXTS = (".csv", ".tsv", ".md")  # what widget_query._derive_table_name / the engine loads


def _resolve_table(vault_root: Path, folder: str, parts: list[str]) -> str:
    """Real vault path of one ``query_tables`` entry (relative to the app folder).

    An explicit supported extension is respected; otherwise exactly one of
    ``TABLE_EXTS`` must exist. Missing or ambiguous -> clear error.
    """
    base = f"{folder}/{'/'.join(parts)}"
    tried = [base] if base.lower().endswith(TABLE_EXTS) else [base + e for e in TABLE_EXTS]
    found = [t for t in tried if _vault_file(vault_root, t).is_file()]
    if not found:
        raise DashboardError([f"tabela {'/'.join(parts)!r} não encontrada no app; tentei: {', '.join(tried)}"])
    if len(found) > 1:
        raise DashboardError([
            f"tabela {'/'.join(parts)!r} ambígua: existem {', '.join(found)}; "
            "informe a extensão em query_tables no app."
        ])
    return found[0]


def _table_paths(vault_root: Path, folder: str, tables: list[str]) -> list[tuple[str, str]]:
    """(real vault path, sql name the app's engine derived) per table."""
    from ..widget_query import _derive_table_name

    out: list[tuple[str, str]] = []
    for t in tables:
        t = t.strip().replace("\\", "/")
        if t.startswith("./"):
            t = t[2:]
        parts = [p for p in t.split("/") if p]
        if not parts or t.startswith("/") or ".." in parts or "." in parts:
            raise DashboardError([f"tabela {t!r}: caminho deve ficar dentro da pasta do app"])
        out.append((_resolve_table(vault_root, folder, parts), _derive_table_name("/".join(parts))))
    return out


def rewrite_query(query: str, renames: dict[str, str]) -> str:
    """Rename table identifiers (lowercase old -> new) in table positions only.

    Replaced: after FROM/JOIN, or as a qualifier (``name.col``). Any other bare
    occurrence of an old name (alias, CTE, column, comma list) is ambiguous -> error.
    """
    toks = [(m.lastgroup, m.group()) for m in _TOKEN.finditer(query)]
    sig = [i for i, (k, _) in enumerate(toks) if k not in ("ws", "cmt")]
    out = [v for _, v in toks]
    # Clause tracking per paren depth, to tell an output alias (``SELECT ... AS name``)
    # from a table alias: only the former is safe to leave untouched.
    clauses: list[str] = ["other"]
    out_aliases: set[str] = set()
    for n, i in enumerate(sig):
        kind, val = toks[i]
        if kind == "other":
            if val == "(":
                clauses.append("other")
            elif val == ")" and len(clauses) > 1:
                clauses.pop()
            continue
        if kind not in ("word", "qid"):
            continue
        low = val.lower()
        prev = toks[sig[n - 1]][1].lower() if n else ""
        if kind == "word":
            if low == "select":
                clauses[-1] = "select"
                continue
            if low in ("from", "join"):
                clauses[-1] = "from"
            elif low in _CLAUSE_KW:
                clauses[-1] = "other"
        name = val[1:-1].replace('""', '"') if kind == "qid" else val
        new = renames.get(name.lower())
        if new is None:
            continue
        nxt = toks[sig[n + 1]][1] if n + 1 < len(sig) else ""
        if prev == ".":
            continue  # column of some qualifier, not a table
        if prev in ("from", "join") or nxt == ".":
            out[i] = new  # always bare: the validator rejects ``FROM "..."``
            continue
        if prev == "as" and clauses[-1] == "select":
            out_aliases.add(name.lower())  # output column alias, not a table
            continue
        if name.lower() in out_aliases:
            continue  # reference to that output alias (ORDER BY / GROUP BY)
        raise DashboardError([
            f"não foi possível reescrever a query com segurança: '{name}' aparece fora de FROM/JOIN "
            "(alias, CTE, coluna ou lista com vírgula). Ajuste a query no app ou recrie o widget."
        ])
    return "".join(out)


def convert_widget(vault_root: Path, folder: str, w: dict[str, Any]) -> dict[str, Any]:
    """App widget (normalized) -> publishable widget dict (without id/position)."""
    from ..widget_query import _derive_table_name

    tables = w.get("query_tables") or []
    if not tables:
        raise DashboardError([
            "o widget não declara query_tables; não dá para saber de quais tabelas ele depende. "
            "Edite o widget no app para listá-las."
        ])
    pairs = _table_paths(vault_root, folder, tables)
    renames: dict[str, str] = {}
    news: set[str] = set()
    for path, old in pairs:
        new = _derive_table_name(path)
        if old.lower() in renames and renames[old.lower()] != new:
            raise DashboardError([f"tabelas com o mesmo nome SQL {old!r}; ambíguo"])
        if new in news and old.lower() not in renames:
            raise DashboardError([f"tabelas colidem após o import: {new!r}"])
        renames[old.lower()] = new
        news.add(new)
    for path, _ in pairs:
        p = _vault_file(vault_root, path)
        if p.exists() and root_escape(vault_root, p):
            raise DashboardError([f"tabela fora do vault: {path!r}"])
    query = rewrite_query(str(w["query"]), renames)
    config = copy.deepcopy(w.get("viz_config") or {})
    if w.get("title"):
        config["title"] = w["title"]
    cw, ch = SIZES[w["size"]] if w.get("size") in SIZES else SIZES["sm" if w["viz_type"] == "kpi" else "md"]
    return {
        "type": w["viz_type"],
        "source": {"tables": list(dict.fromkeys(p for p, _ in pairs)), "query": query},
        "config": config, "w": cw, "h": ch,
    }

