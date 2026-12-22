# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Hybrid (FTS5 + GraphRAG vectors) vault search: fusion, fallback, tool/route wiring."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from platform_core import vault_hybrid as vh
from platform_core import vault_search as vs
from platform_core.tools import vault_tool


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _chunk(path, content="chunk text", heading="H", score=0.9):
    return SimpleNamespace(source_path=path, content=content, heading=heading, score=score)


class FakeEngine:
    def __init__(self, chunks=None, exc=None, delay=0.0):
        self.chunks, self.exc, self.delay, self.calls = chunks or [], exc, delay, []

    async def retrieve(self, query, top_k=10):
        self.calls.append((query, top_k))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc:
            raise self.exc
        return self.chunks


@pytest.fixture
def idx(tmp_path, monkeypatch):
    monkeypatch.setattr(vs, "_INDEX_PATH", tmp_path / "idx.sqlite")
    monkeypatch.setattr(vs, "_VAULT_ROOT", tmp_path / "vault")
    vs.index_path("budget.md", "quarterly budget forecast and invoice approval")
    vs.index_path("notes/kernel.md", "kernel scheduler latency notes")
    vs.index_path("misc.md", "nothing relevant here at all")
    return tmp_path


# ── pure fusion ──────────────────────────────────────────────────────────────

def test_fuse_files_marks_source_and_prefers_fts_snippet():
    vec = [{"source_path": "a.md", "content": "vec text", "heading": "Intro"},
           {"source_path": "b.md", "content": "only vec", "heading": ""}]
    fts = [{"path": "a.md", "snippet": "has <mark>kw</mark>", "score": -1},
           {"path": "c.md", "snippet": "fts only", "score": -2}]
    out = vh.fuse_files(vec, fts, 10)
    by = {r["path"]: r for r in out}
    assert out[0]["path"] == "a.md"  # present in both legs -> first
    assert by["a.md"]["source"] == "both" and by["a.md"]["snippet"] == "has <mark>kw</mark>"
    assert by["a.md"]["heading"] == "Intro"
    assert by["b.md"]["source"] == "vector" and by["b.md"]["snippet"] == "only vec"
    assert by["c.md"]["source"] == "fts"


def test_fuse_files_limit_and_empty():
    assert vh.fuse_files([], [], 5) == []
    vec = [{"source_path": f"v{i}.md", "content": "", "heading": ""} for i in range(10)]
    assert len(vh.fuse_files(vec, [], 3)) == 3


def test_rrf_merge_keeps_fts_only_cards_and_limit():
    vec = [{"source_path": "a.md", "score": 0.9}, {"source_path": "b.md", "score": 0.8}]
    fts = [{"path": "z.md", "snippet": "x", "score": -1}]
    merged, order = vh.rrf_merge(vec, fts, 10)
    z = next(r for r in merged if r["source_path"] == "z.md")
    assert z["source"] == "fts" and z["chunk_id"] == "fts:z.md"
    assert set(order) == {"a.md", "b.md", "z.md"}
    assert len(vh.rrf_merge(vec * 5, fts, 2)[0]) == 2


def test_graph_route_uses_shared_rrf():
    from platform_core.server.routes import graph
    assert graph._hybrid_merge is vh.rrf_merge


# ── hybrid_search ────────────────────────────────────────────────────────────

def test_semantic_hit_without_shared_words_is_found(idx):
    eng = FakeEngine([_chunk("notes/kernel.md", "scheduler jitter", "Perf")])
    out = run(vh.hybrid_search("cpu contention", limit=5, engine=eng))
    assert out["mode"] == "hybrid"
    assert [r["path"] for r in out["results"]] == ["notes/kernel.md"]
    assert out["results"][0]["source"] == "vector"
    assert eng.calls == [("cpu contention", 10)]


def test_both_legs_agree_ranks_first(idx):
    eng = FakeEngine([_chunk("misc.md"), _chunk("budget.md")])
    out = run(vh.hybrid_search("budget", limit=5, engine=eng))
    assert out["results"][0]["path"] == "budget.md"
    assert out["results"][0]["source"] == "both"


def test_no_engine_falls_back_to_keyword_with_note(idx, monkeypatch):
    monkeypatch.setattr(vh, "_graphrag_engine", lambda: None)
    out = run(vh.hybrid_search("budget", limit=5))
    assert out["mode"] == "keyword" and "unavailable" in out["note"]
    assert [r["path"] for r in out["results"]] == ["budget.md"]
    assert set(out["results"][0]) == {"path", "snippet", "score"}  # plain FTS shape


def test_engine_error_falls_back(idx):
    out = run(vh.hybrid_search("budget", engine=FakeEngine(exc=ValueError("inhomogeneous"))))
    assert out["mode"] == "keyword" and "semantic search failed" in out["note"]
    assert out["results"][0]["path"] == "budget.md"


def test_engine_timeout_falls_back(idx, monkeypatch):
    monkeypatch.setattr(vh, "VECTOR_TIMEOUT_S", 0.05)
    out = run(vh.hybrid_search("budget", engine=FakeEngine(delay=1.0)))
    assert out["mode"] == "keyword" and "timed out" in out["note"]
    assert out["results"][0]["path"] == "budget.md"


def test_empty_query(idx):
    assert run(vh.hybrid_search("   "))["results"] == []


# ── tool + registry wiring ───────────────────────────────────────────────────

def test_tool_keyword_mode_is_sync_and_tagged(idx):
    out = json.loads(vault_tool.handle_vault_tool("vault_search", {"query": "kernel", "mode": "keyword"}))
    assert out["ok"] and out["mode"] == "keyword"
    assert out["results"][0]["path"] == "notes/kernel.md"


def test_tool_default_is_hybrid_and_rejects_bad_mode(idx, monkeypatch):
    eng = FakeEngine([_chunk("misc.md")])
    monkeypatch.setattr(vh, "_graphrag_engine", lambda: eng)
    res = vault_tool.handle_vault_tool("vault_search", {"query": "anything"})
    out = json.loads(run(res))
    assert out["ok"] and out["mode"] == "hybrid" and out["results"][0]["path"] == "misc.md"
    bad = json.loads(vault_tool.handle_vault_tool("vault_search", {"query": "x", "mode": "nope"}))
    assert not bad["ok"]


def test_registry_awaits_async_vault_search(idx, monkeypatch, tmp_path):
    """The bridge wrapper must await the coroutine, not json.dumps it."""
    from platform_core.agent._loom_bridge.registry import AgentHandlers, build_tool_registry
    from platform_core.skills.registry import SkillRegistry

    eng = FakeEngine([_chunk("notes/kernel.md")])
    monkeypatch.setattr(vh, "_graphrag_engine", lambda: eng)
    reg = build_tool_registry(skill_registry=SkillRegistry(tmp_path / "skills"), handlers=AgentHandlers())
    res = run(reg.dispatch("vault_search", {"query": "scheduling"}))
    assert not res.is_error
    out = json.loads(res.text)
    assert out["mode"] == "hybrid" and out["results"][0]["path"] == "notes/kernel.md"
    res = run(reg.dispatch("vault_search", {"query": "kernel", "mode": "keyword"}))
    assert json.loads(res.text)["mode"] == "keyword"


def test_route_modes(idx, monkeypatch):
    from fastapi import HTTPException

    from platform_core.server.routes.vault import vault_search_endpoint

    kw = run(vault_search_endpoint(q="budget"))
    assert kw["count"] == 1 and "mode" not in kw
    monkeypatch.setattr(vh, "_graphrag_engine", lambda: FakeEngine([_chunk("misc.md")]))
    hy = run(vault_search_endpoint(q="budget", mode="hybrid"))
    assert hy["mode"] == "hybrid" and {r["path"] for r in hy["results"]} == {"budget.md", "misc.md"}
    with pytest.raises(HTTPException):
        run(vault_search_endpoint(q="x", mode="bogus"))


def test_vector_pool_is_capped_for_large_limits(idx):
    eng = FakeEngine([_chunk("misc.md")])
    run(vh.hybrid_search("budget", limit=100, engine=eng))
    assert eng.calls == [("budget", vh._VECTOR_POOL_MAX)]


def test_scoped_loose_search_over_a_real_index(idx):
    from platform_core import vault_hybrid as vh

    res = asyncio.run(vh.hybrid_search("scheduler budget latency", 5, engine=None, scope=["notes"], any_term=True))
    assert [r["path"] for r in res["results"]] == ["notes/kernel.md"]
    assert asyncio.run(vh.hybrid_search("scheduler budget latency", 5, engine=None))["results"] == [], "all-words stays strict"
