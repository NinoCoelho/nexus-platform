# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Governance rules for agent writes into the (per-user, bot-shared) vault.

Every bot of a user shares one vault, so notes must land where the user (and
any other bot) will look for them. ``vault_write`` runs each agent write
through :func:`apply_write_rules`:

1. **Names** — every path segment becomes an ASCII kebab-case slug (accents
   and spaces would break ``vault://`` links, FTS and Windows/Syncthing); the
   human title with accents goes to the frontmatter instead.
2. **Taxonomy** — the top-level folder must be one of :data:`ROOTS`, a folder
   the user already created (or listed in ``_system/vault-rules.md``);
   anything else is *corrected* into ``inbox/`` with a suggestion back to the
   agent. :data:`RESERVED` folders belong to the system and are refused.
3. **Metadata** — the frontmatter is completed (title, tags, created,
   updated, source) without overwriting fields the agent or user wrote.

The UI's own ``PUT /vault/file`` does not go through here: users organise
their vault however they like.
"""

from __future__ import annotations

import datetime as _dt
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Top-level folders the agent writes into (English, stable across languages).
ROOTS: dict[str, str] = {
    "inbox": "sem classificação — destino da correção automática",
    "notes": "notas de assunto, duráveis (uma ideia por arquivo)",
    "research": "pesquisas e análises concluídas",
    "docs": "resumos e análises de documentos (o original fica em uploads/)",
    "people": "pessoas e organizações",
    "areas": "projetos e áreas do usuário, em areas/<slug>/",
    "meetings": "reuniões e decisões, meetings/AAAA-MM-DD-<slug>.md",
    "journal": "registros datados, journal/AAAA-MM-DD.md",
    "memory": "fatos rápidos (memory_write)",
    "apps": "apps de dados: apps/<slug>/ com as tabelas (datatable_manage) e o painel _data.md",
}

# System-owned top-level folders: written only by their own tools/routes.
RESERVED: frozenset[str] = frozenset(
    {"uploads", "projects", "calendars", "sessions", "_system"}
)

RULES_FILE = "_system/vault-rules.md"
MAX_TAGS = 6
_MAX_SEGMENT = 80
_TEXT_EXTS = {".md", ".mdx", ".markdown"}

_RULES_TEMPLATE = """---
title: Regras do vault
extra_roots: []
---

# Regras do vault

Este arquivo descreve como os bots organizam as notas. Todos os bots usam o
mesmo vault, então as notas ficam em pastas por assunto, nunca na pasta de um
bot.

## Pastas de primeiro nível

{roots}

Pastas reservadas ao sistema: `uploads/`, `projects/` (pastas dos bots),
`Calendars/`, `sessions/`, `_system/`.

Para permitir outra pasta de primeiro nível, acrescente o nome em
`extra_roots` acima (ex.: `extra_roots: [receitas, viagens]`). Pastas que você
cria pela tela do Vault também são aceitas automaticamente.

## Nomes, metadados, tags e links

- Nomes de arquivo e subpasta no idioma da conversa, sem acento nem espaço
  (`beneficios-tekstream-2027.md`); o título com acento fica no `title`.
- Cada nota tem `title`, `tags` (até 6, reusando as existentes), `created`,
  `updated` e `source` (a conversa de origem).
- Notas relacionadas e arquivos de origem são ligados com `vault://caminho`.
"""


class ReservedPathError(ValueError):
    """The agent tried to write into a system-owned folder."""


@dataclass
class WriteDecision:
    path: str
    content: str
    corrected_from: str | None = None
    suggestion: str | None = None
    notes: list[str] = field(default_factory=list)


# ── names ────────────────────────────────────────────────────────────────


def slugify(segment: str) -> str:
    """ASCII kebab-case: 'Benefícios TekStream 2027' → 'beneficios-tekstream-2027'."""
    norm = unicodedata.normalize("NFKD", segment)
    ascii_ = norm.encode("ascii", "ignore").decode("ascii").lower()
    ascii_ = re.sub(r"[^a-z0-9._-]+", "-", ascii_)
    ascii_ = re.sub(r"-{2,}", "-", ascii_).strip("-.")
    return ascii_[:_MAX_SEGMENT].rstrip("-.")


def slugify_path(path: str) -> str:
    """Slug every segment; keep the extension; add ``.md`` when there's none."""
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts:
        raise ValueError("empty path")
    if any(p == ".." for p in parts):
        raise ValueError("path must stay inside the vault")
    *dirs, name = parts
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem or " " in ext or len(ext) > 10:
        stem, ext = name, "md"
    out_dirs = [slugify(d) for d in dirs]
    out_name = f"{slugify(stem) or 'nota'}.{slugify(ext) or 'md'}"
    out_dirs = [d for d in out_dirs if d]
    return "/".join([*out_dirs, out_name])


# ── taxonomy ─────────────────────────────────────────────────────────────


def _extra_roots(vault_root: Path) -> set[str]:
    """User additions: existing top-level folders + ``extra_roots`` in the rules file."""
    extra: set[str] = set()
    try:
        for child in vault_root.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                extra.add(child.name.lower())
    except OSError:
        pass
    rules = vault_root / RULES_FILE
    try:
        fm, _ = _split_frontmatter(rules.read_text(encoding="utf-8"))
        for r in (fm or {}).get("extra_roots") or []:
            if isinstance(r, str) and r.strip():
                extra.add(slugify(r))
    except OSError:
        pass
    return extra


def _suggest_root(path: str) -> str:
    low = path.lower()
    hints = (
        ("research", ("pesquis", "research", "analis", "estudo", "comparativ")),
        ("people", ("pessoa", "people", "contato", "cliente", "empresa")),
        ("meetings", ("reuni", "meeting", "ata", "decis")),
        ("docs", ("doc", "contrato", "relatorio", "pdf", "manual")),
        ("journal", ("diario", "journal", "log")),
        ("areas", ("projeto", "project", "area")),
    )
    for root, keys in hints:
        if any(k in low for k in keys):
            return root
    return "notes"


def classify(path: str, vault_root: Path) -> tuple[str, str | None, str | None]:
    """Return ``(final_path, corrected_from, suggestion)`` for a slugged path.

    Raises :class:`ReservedPathError` for system folders.
    """
    top, _, rest = path.partition("/")
    if top in RESERVED or top.startswith("."):
        raise ReservedPathError(
            f"'{top}/' é reservada ao sistema. Use uma destas pastas: "
            + ", ".join(f"{r}/" for r in ROOTS)
        )
    if not rest:  # file at the vault root
        return f"inbox/{path}", path, _suggest_root(path)
    if top in ROOTS or top in _extra_roots(vault_root):
        return path, None, None
    return f"inbox/{path}", path, _suggest_root(path)


# ── metadata ─────────────────────────────────────────────────────────────


def _split_frontmatter(content: str) -> tuple[dict[str, Any] | None, str]:
    if content.startswith("---"):
        end = content.find("\n---", 3)
        if end != -1:
            try:
                fm = yaml.safe_load(content[3:end]) or {}
            except yaml.YAMLError:
                return None, content
            if isinstance(fm, dict):
                return fm, content[end + 4:].lstrip("\n")
    return None, content


def normalize_tags(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = re.split(r"[,\s]+", raw)
    out: list[str] = []
    for t in raw or []:
        if not isinstance(t, str):
            continue
        s = slugify(t.lstrip("#"))
        if s and s not in out:
            out.append(s)
    return out[:MAX_TAGS]


def _h1(body: str) -> str | None:
    m = re.search(r"^#\s+(.+?)\s*#*\s*$", body, re.MULTILINE)
    return m.group(1).strip() if m else None


def _title_from(body: str, path: str) -> str:
    h1 = _h1(body)
    if h1:
        return h1
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem.replace("-", " ").strip().capitalize() or "Nota"


def ensure_frontmatter(
    content: str,
    *,
    path: str,
    source: str | None,
    today: _dt.date,
    previous: str | None = None,
) -> str:
    """Complete the note's frontmatter; never drop what the writer set.

    ``previous`` is the file's current content (overwrite): its ``created``
    and ``source`` survive.
    """
    fm, body = _split_frontmatter(content)
    fm = dict(fm or {})
    prev_fm, _ = _split_frontmatter(previous or "")
    prev_fm = prev_fm or {}

    # The new content's own H1 wins over the old title: an overwrite that
    # retitles the note must not keep showing the previous name.
    fm.setdefault("title", _h1(body) or prev_fm.get("title") or _title_from(body, path))
    tags = normalize_tags(fm.get("tags") if "tags" in fm else prev_fm.get("tags"))
    fm["tags"] = tags
    fm["created"] = str(prev_fm.get("created") or fm.get("created") or today.isoformat())
    fm["updated"] = today.isoformat()
    if source and not fm.get("source"):
        fm["source"] = prev_fm.get("source") or source

    order = ["title", "tags", "created", "updated", "source"]
    ordered = {k: fm[k] for k in order if k in fm}
    ordered.update({k: v for k, v in fm.items() if k not in ordered})
    head = yaml.safe_dump(ordered, allow_unicode=True, sort_keys=False, default_flow_style=None).strip()
    return f"---\n{head}\n---\n\n{body.lstrip()}"


# ── entry point ──────────────────────────────────────────────────────────


def ensure_rules_file(vault_root: Path) -> None:
    """Seed ``_system/vault-rules.md`` once; never overwrite the user's copy."""
    target = vault_root / RULES_FILE
    if target.exists():
        return
    roots = "\n".join(f"- `{name}/` — {desc}" for name, desc in ROOTS.items())
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_RULES_TEMPLATE.format(roots=roots), encoding="utf-8")
    except OSError:
        pass


def apply_write_rules(
    path: str,
    content: str,
    *,
    vault_root: Path,
    source: str | None = None,
    today: _dt.date | None = None,
) -> WriteDecision:
    """Slug → taxonomy → frontmatter. Raises ReservedPathError / ValueError.

    Structural files (kanban boards, data tables, calendars — any frontmatter
    key ending in ``-plugin``) are written exactly as asked: they live in
    their own folders with their own schema, and renaming or re-filing them
    would break the views that read them.
    """
    fm, _ = _split_frontmatter(content)
    if fm and any(isinstance(k, str) and k.endswith("-plugin") for k in fm):
        clean = path.strip().lstrip("/")
        if ".." in clean.split("/"):
            raise ValueError("path must stay inside the vault")
        return WriteDecision(path=clean, content=content)
    raw_top = path.replace("\\", "/").strip().lstrip("/").split("/", 1)[0]
    if raw_top.startswith("."):  # checked before slugging, which drops the dot
        raise ReservedPathError(f"'{raw_top}/' é reservada ao sistema.")
    slugged = slugify_path(path)
    final, corrected_from, suggestion = classify(slugged, vault_root)
    decision = WriteDecision(path=final, content=content, corrected_from=corrected_from, suggestion=suggestion)
    if slugged != path.strip("/") and corrected_from is None:
        decision.notes.append(f"nome normalizado: {path} → {slugged}")
    if Path(final).suffix.lower() in _TEXT_EXTS:
        previous = None
        target = vault_root / final
        if target.is_file():
            try:
                previous = target.read_text(encoding="utf-8")
            except OSError:
                previous = None
        decision.content = ensure_frontmatter(
            content,
            path=final,
            source=source,
            today=today or _dt.date.today(),
            previous=previous,
        )
    return decision
