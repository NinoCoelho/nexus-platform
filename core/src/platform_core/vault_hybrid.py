# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Hybrid vault search: FTS5 keywords fused with GraphRAG vector hits (RRF).

There is deliberately no second vector index here. The GraphRAG engine already
embeds every vault chunk in the background (``agent/graphrag_manager``), so
hybrid search reuses those vectors and only pays for one query embedding per
call. When the engine is off, still initialising, slow, or errors out, every
entry point degrades to plain FTS5 results — hybrid search must never be worse
than the keyword search it extends.

``rrf_merge`` is the reciprocal-rank fusion shared with
``/graph/knowledge/query``; ``hybrid_search`` is the file-level variant used by
the agent's ``vault_search`` tool and ``/vault/search?mode=hybrid``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Sequence

from . import vault_search

log = logging.getLogger(__name__)

RRF_K = 60.0
# The first query after boot may have to load the embedding model; keyword
# search is instant, so never make the caller wait long for the vector leg.
VECTOR_TIMEOUT_S = 8.0
_SNIPPET_CHARS = 300
# Chunks asked of the vector index. Ranks past the first few dozen add almost
# nothing to the fusion, and a UI request with limit=100 must not fetch 200.
_VECTOR_POOL_MAX = 60


def rrf_merge(
    vector_results: list[dict], fts_hits: list[dict], limit: int
) -> tuple[list[dict], list[str]]:
    """Reciprocal-rank fusion of vector chunks + FTS file hits.

    RRF scores files: ``Σ 1/(k + rank)`` with k=60 (standard). Vector
    chunks are re-ordered by their file's fused rank (chunk order kept as
    tiebreak); FTS-only files are appended as keyword-result cards so exact
    keyword matches (file names, tags, rare terms the embedder misses) are
    never lost. Returns (merged_results, fused_path_order).
    """
    k = RRF_K
    fused: dict[str, float] = {}
    for rank, r in enumerate(vector_results):
        p = r["source_path"]
        fused[p] = fused.get(p, 0.0) + 1.0 / (k + rank + 1)
    for rank, h in enumerate(fts_hits):
        p = h["path"]
        fused[p] = fused.get(p, 0.0) + 1.0 / (k + rank + 1)

    ranked = sorted(fused, key=lambda p: -fused[p])
    order = {p: i for i, p in enumerate(ranked)}

    merged = sorted(
        vector_results,
        key=lambda r: (order.get(r["source_path"], 1 << 30), -r.get("score", 0.0)),
    )
    vector_paths = {r["source_path"] for r in vector_results}
    fts_only = [
        {
            "chunk_id": f"fts:{h['path']}",
            "source_path": h["path"],
            "heading": "",
            "content": h.get("snippet", ""),
            "score": 0.0,
            "source": "fts",
            "related_entities": [],
        }
        for h in fts_hits
        if h["path"] not in vector_paths
    ]
    fts_only.sort(key=lambda r: order.get(r["source_path"], 1 << 30))
    return (merged + fts_only)[:limit], ranked


def fuse_files(vector_chunks: list[dict], fts_hits: list[dict], limit: int) -> list[dict]:
    """File-level RRF: one result per file, best evidence first.

    Each result is ``{path, snippet, score, source, heading}`` where ``score``
    is the fused RRF score (higher is better), ``source`` is ``"fts"``,
    ``"vector"`` or ``"both"`` and ``snippet`` prefers the FTS excerpt (it has
    ``<mark>`` highlights) over the vector chunk text.
    """
    scores: dict[str, float] = {}
    via: dict[str, set[str]] = {}
    snippet: dict[str, str] = {}
    heading: dict[str, str] = {}

    for rank, c in enumerate(vector_chunks):
        p = c["source_path"]
        scores[p] = scores.get(p, 0.0) + 1.0 / (RRF_K + rank + 1)
        via.setdefault(p, set()).add("vector")
        if p not in heading:  # first chunk = this file's best-ranked chunk
            heading[p] = c.get("heading", "") or ""
            snippet.setdefault(p, (c.get("content", "") or "")[:_SNIPPET_CHARS])
    for rank, h in enumerate(fts_hits):
        p = h["path"]
        scores[p] = scores.get(p, 0.0) + 1.0 / (RRF_K + rank + 1)
        via.setdefault(p, set()).add("fts")
        if h.get("snippet"):
            snippet[p] = h["snippet"]

    ranked = sorted(scores, key=lambda p: -scores[p])[:limit]
    return [
        {
            "path": p,
            "snippet": snippet.get(p, ""),
            "score": round(scores[p], 5),
            "source": "both" if len(via[p]) == 2 else next(iter(via[p])),
            "heading": heading.get(p, ""),
        }
        for p in ranked
    ]


def _fts(query: str, limit: int, any_term: bool = False) -> list[dict]:
    if vault_search.is_empty():
        vault_search.rebuild_from_disk()
    return vault_search.search(query, limit=limit, any_term=any_term)


def in_scope(path: str, scope: "Sequence[str]") -> bool:
    """``path`` is one of the scope entries (a document) or inside one (a folder). Vault-relative, ``/``-separated."""
    p = path.strip("/")
    return any(p == s.strip("/") or p.startswith(s.strip("/") + "/") for s in scope if s.strip("/"))


def _chunk_dict(r: Any) -> dict:
    return {
        "source_path": r.source_path,
        "heading": getattr(r, "heading", "") or "",
        "content": getattr(r, "content", "") or "",
        "score": float(getattr(r, "score", 0.0) or 0.0),
    }


def _graphrag_engine() -> Any | None:
    from .agent.graphrag_manager import get_engine

    return get_engine()


async def hybrid_search(
    query: str, limit: int = 10, *, engine: Any | None = None, scope: "Sequence[str] | None" = None, any_term: bool = False,
) -> dict:
    """Keyword + semantic search. Returns ``{"mode", "results", "note"?}``.

    ``scope`` (vault folders/documents) keeps only results inside them; ``any_term`` makes the keyword leg match any
    word instead of all of them (for long, natural-language queries).

    ``mode`` is ``"hybrid"`` when vector hits were fused, or ``"keyword"``
    when the semantic leg was unavailable (``note`` says why) and the results
    are the plain FTS5 ones (``{path, snippet, score}`` as ``vault_search.search``).
    """
    query = (query or "").strip()
    if not query:
        return {"mode": "keyword", "results": []}
    limit = max(1, int(limit))
    pool = limit * (8 if scope else 2)  # a scope filters AFTER ranking, so look deeper to still fill the limit

    async def fts_scoped() -> list[dict]:
        hits = await asyncio.to_thread(_fts, query, pool, any_term)
        return [h for h in hits if in_scope(h["path"], scope)] if scope else hits

    fts_task = fts_scoped()
    eng = engine if engine is not None else _graphrag_engine()
    if eng is None:
        return {
            "mode": "keyword",
            "results": (await fts_task)[:limit],
            "note": "semantic index unavailable (GraphRAG off or not ready); keyword results only",
        }

    vec_task = asyncio.wait_for(eng.retrieve(query, top_k=min(pool, _VECTOR_POOL_MAX)), timeout=VECTOR_TIMEOUT_S)
    fts_res, vec_res = await asyncio.gather(fts_task, vec_task, return_exceptions=True)
    for r in (fts_res, vec_res):
        if isinstance(r, asyncio.CancelledError):
            raise r

    if isinstance(fts_res, BaseException):
        log.warning("hybrid_search: keyword leg failed: %r", fts_res)
        fts_res = []
    if isinstance(vec_res, BaseException):
        reason = "timed out" if isinstance(vec_res, asyncio.TimeoutError) else str(vec_res)[:120]
        log.warning("hybrid_search: semantic leg failed: %r", vec_res)
        return {
            "mode": "keyword",
            "results": fts_res[:limit],
            "note": f"semantic search failed ({reason}); keyword results only",
        }

    chunks = [_chunk_dict(r) for r in vec_res]
    if scope:
        chunks = [c for c in chunks if in_scope(c["source_path"], scope)]
    return {"mode": "hybrid", "results": fuse_files(chunks, fts_res, limit)}
