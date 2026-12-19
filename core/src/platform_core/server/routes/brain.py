# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Brain API — a janela da memória do agente.

Agrega o que o agente *sabe e lembra*: notas de ``vault/memory`` (inclui os
insights do dream, que são memória derivada) e contadores do GraphRAG.
Sugestões (skills do dream, propostas de taxonomia) NÃO entram aqui.
"""

from __future__ import annotations

import logging
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ...home import vault_root

log = logging.getLogger(__name__)

router = APIRouter(prefix="/brain", tags=["brain"])

_FORGOTTEN = "_forgotten"
_INSIGHTS = "dream-insights"
_KEY_RE = re.compile(r"^[a-z0-9/_-]+$")
_FM_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.DOTALL)
_DATE_DIR_RE = re.compile(r"/\d{4}/\d{2}/\d{2}/")
_PREVIEW = 220


def _memory_dir() -> Path:
    return vault_root() / "memory"


def _parse(text: str) -> tuple[dict[str, str], str]:
    """Frontmatter YAML-lite (chave: valor) + corpo. Tolerante a notas sem cabeçalho."""
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep:
            meta[k.strip()] = v.strip()
    return meta, text[m.end():]


def _tags(raw: str) -> list[str]:
    # Aceita `[a, b]`, `["a", "b"]` e aninhado `[["a", "b"]]` (já gravado assim por aí).
    return re.findall(r"[^\s,\[\]\"']+", raw)


_MD_NOISE = re.compile(r"(\*\*|__|`|^#{1,6}\s*|^\s*[-*>]\s+|\[([^\]]*)\]\([^)]*\))", re.MULTILINE)


def _plain(body: str, title: str) -> str:
    """Texto corrido para o preview: sem o título repetido nem sintaxe markdown."""
    lines = body.strip().splitlines()
    if lines and lines[0].lstrip("# ").strip() == title:
        lines = lines[1:]
    text = _MD_NOISE.sub(lambda m: m.group(2) or "", "\n".join(lines))
    return " ".join(text.split())


def _title(key: str, body: str) -> str:
    for line in body.splitlines():
        if line.startswith("#"):
            return line.lstrip("# ").strip() or key
    return key.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ")


def _iter_notes() -> list[dict[str, Any]]:
    md = _memory_dir()
    if not md.exists():
        return []
    notes: list[dict[str, Any]] = []
    for f in md.rglob("*.md"):
        rel = f.relative_to(md)
        if any(p.startswith(".") or p == _FORGOTTEN for p in rel.parts):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
            mtime = f.stat().st_mtime
        except OSError:
            continue
        key = _DATE_DIR_RE.sub("/", rel.with_suffix("").as_posix())
        raw_key = rel.with_suffix("").as_posix()
        meta, body = _parse(text)
        title = _title(raw_key, body)
        insight = rel.parts[0] == _INSIGHTS
        notes.append({
            "key": raw_key,
            "display_key": key,
            "kind": "insight" if insight else "memory",
            "title": title,
            "preview": _plain(body, title)[:_PREVIEW],
            "tags": _tags(meta.get("tags", "")),
            "pinned": meta.get("pinned", "").lower() == "true",
            "confidence": meta.get("confidence") or None,
            "source_session": meta.get("source_session") or None,
            "source_path": f"memory/{rel.as_posix()}",
            "ts": datetime.fromtimestamp(mtime, tz=UTC).isoformat(),
            "_mtime": mtime,
        })
    notes.sort(key=lambda n: n["_mtime"], reverse=True)
    return notes


def _public(n: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in n.items() if not k.startswith("_")}


def _graph_counts() -> dict[str, Any]:
    try:
        from ...agent.graphrag_manager import get_engine

        engine = get_engine()
        if engine is None:
            return {"enabled": False, "entities": 0, "relations": 0, "top": []}
        g = engine._entity_graph
        top: list[dict[str, Any]] = []
        try:
            ents = sorted(g.list_entities(), key=lambda e: -getattr(e, "degree", 0))[:5]
            top = [{"id": e.id, "name": e.name, "type": e.type} for e in ents]
        except Exception:  # noqa: BLE001 — API do grafo varia; "top" é opcional
            top = []
        return {"enabled": True, "entities": g.count_entities(), "relations": g.count_triples(), "top": top}
    except Exception:  # noqa: BLE001
        log.debug("brain: graph counts unavailable", exc_info=True)
        return {"enabled": False, "entities": 0, "relations": 0, "top": []}


@router.get("/overview")
async def overview() -> dict[str, Any]:
    notes = _iter_notes()
    week_ago = (datetime.now(UTC) - timedelta(days=7)).timestamp()
    memories = [n for n in notes if n["kind"] == "memory"]
    return {
        "memories": len(memories),
        "insights": len(notes) - len(memories),
        "pinned": sum(1 for n in notes if n["pinned"]),
        "new_this_week": sum(1 for n in notes if n["_mtime"] >= week_ago),
        "last_updated": notes[0]["ts"] if notes else None,
        "graph": _graph_counts(),
    }


@router.get("/feed")
async def feed(
    limit: int = Query(30, ge=1, le=200),
    since: str | None = Query(None, description="ISO-8601; só itens mais novos"),
    kind: str | None = Query(None, pattern="^(memory|insight)$"),
) -> dict[str, Any]:
    cutoff = 0.0
    if since:
        try:
            cutoff = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid 'since'")
    items = [n for n in _iter_notes() if n["_mtime"] > cutoff and (kind is None or n["kind"] == kind)]
    return {"items": [_public(n) for n in items[:limit]], "total": len(items)}


class KeyBody(BaseModel):
    key: str


def _resolve(key: str) -> Path:
    if ".." in key or not _KEY_RE.match(key):
        raise HTTPException(status_code=400, detail="invalid key")
    path = _memory_dir() / f"{key}.md"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="memory not found")
    return path


def _reindex() -> None:
    try:
        from ...vault_search import rebuild_from_disk

        rebuild_from_disk()
    except Exception:  # noqa: BLE001 — índice é best-effort; disco é a fonte da verdade
        log.debug("brain: reindex skipped", exc_info=True)


def _carry_graph_manifest(rel: str, old: str, new: str) -> None:
    """Fixar só muda um flag: não deve custar uma re-extração GraphRAG (LLM).

    Se a versão antiga já estava indexada, marca a nova como indexada.
    """
    try:
        from ...agent.graphrag_manager import _is_indexed, _mark_indexed

        if _is_indexed(rel, old):
            _mark_indexed(rel, new)
    except Exception:  # noqa: BLE001 — otimização; no pior caso reindexa
        log.debug("brain: manifest carry skipped", exc_info=True)


def _set_pinned(text: str, pinned: bool) -> str:
    m = _FM_RE.match(text)
    line = f"pinned: {'true' if pinned else 'false'}"
    if not m:
        return f"---\n{line}\n---\n\n{text}"
    head = [ln for ln in m.group(1).splitlines() if not ln.startswith("pinned:")]
    return "---\n" + "\n".join([*head, line]) + "\n---\n" + text[m.end():]


@router.post("/memory/pin")
async def pin(body: KeyBody, pinned: bool = True) -> dict[str, Any]:
    path = _resolve(body.key)
    old = path.read_text(encoding="utf-8")
    new = _set_pinned(old, pinned)
    path.write_text(new, encoding="utf-8")
    _carry_graph_manifest(f"memory/{body.key}.md", old, new)
    _reindex()
    return {"ok": True, "key": body.key, "pinned": pinned}


@router.post("/memory/forget")
async def forget(body: KeyBody) -> dict[str, Any]:
    """Move a nota para ``memory/_forgotten/`` (reversível; some do prompt e da busca)."""
    path = _resolve(body.key)
    dest = _memory_dir() / _FORGOTTEN / f"{body.key}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(dest))
    _reindex()
    return {"ok": True, "key": body.key}
