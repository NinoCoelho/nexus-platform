"""GraphRAG scheduling: latest version only, and no data tables."""

from __future__ import annotations

import asyncio

import pytest

from platform_core.agent import graphrag_manager as gm

TABLE = "---\ndata-table-plugin: basic\n---\n\n| a |\n"


class FakeEngine:
    def __init__(self) -> None:
        self.indexed: list[tuple[str, str]] = []
        self.removed: list[str] = []
        self.gate: asyncio.Event | None = None

    async def index_source(self, path: str, content: str) -> None:
        if self.gate is not None:
            await self.gate.wait()
        self.indexed.append((path, content))

    def remove_source(self, path: str) -> None:
        self.removed.append(path)

    def list_conflicts(self) -> list:
        return []


@pytest.fixture
def engine(monkeypatch):
    fake = FakeEngine()
    known: set[str] = set()
    monkeypatch.setattr(gm, "_engine", fake)
    monkeypatch.setattr(gm, "_index_semaphore", None)
    monkeypatch.setattr(gm, "_QUIET_S", 0.05)
    monkeypatch.setattr(gm, "_MAX_WAIT_S", 0.5)
    monkeypatch.setattr(gm, "_is_indexed", lambda p, c: False)
    monkeypatch.setattr(gm, "_mark_indexed", lambda p, c: known.add(p))
    monkeypatch.setattr(gm, "_manifest_has_path", lambda p: p in known)
    monkeypatch.setattr(gm, "_manifest_remove_path", known.discard)
    gm._pending.clear()
    gm._path_tasks.clear()
    fake.known = known
    yield fake


async def _settle() -> None:
    async with asyncio.timeout(5):
        while gm._path_tasks:
            await asyncio.sleep(0.01)


async def test_many_writes_index_only_the_last(engine):
    for i in range(100):
        gm.schedule_index("a.md", f"v{i}")
    await _settle()
    assert engine.indexed == [("a.md", "v99")]


async def test_paths_are_independent(engine):
    gm.schedule_index("a.md", "a")
    gm.schedule_index("b.md", "b")
    await _settle()
    assert sorted(engine.indexed) == [("a.md", "a"), ("b.md", "b")]


async def test_a_note_that_never_goes_quiet_is_still_indexed(engine, monkeypatch):
    monkeypatch.setattr(gm, "_MAX_WAIT_S", 0.1)
    for i in range(30):
        gm.schedule_index("a.md", f"v{i}")
        await asyncio.sleep(0.01)
    assert engine.indexed
    await _settle()
    assert engine.indexed[-1] == ("a.md", "v29")


async def test_writes_during_indexing_give_one_more_pass(engine):
    engine.gate = asyncio.Event()
    gm.schedule_index("a.md", "v0")
    while "a.md" not in gm._indexing:
        await asyncio.sleep(0.01)
    for i in range(1, 20):
        gm.schedule_index("a.md", f"v{i}")
    engine.gate.set()
    await _settle()
    assert engine.indexed == [("a.md", "v0"), ("a.md", "v19")]


async def test_delete_drops_the_pending_write(engine):
    gm.schedule_index("a.md", "v0")
    gm.remove_source("a.md")
    await _settle()
    assert engine.indexed == []


async def test_delete_during_indexing_removes_the_entry_again(engine):
    engine.gate = asyncio.Event()
    gm.schedule_index("a.md", "v0")
    while "a.md" not in gm._indexing:
        await asyncio.sleep(0.01)
    gm.remove_source("a.md")
    engine.gate.set()
    await _settle()
    assert engine.removed == ["a.md", "a.md"]
    assert "a.md" not in engine.known


async def test_data_tables_are_not_indexed(engine):
    gm.schedule_index("t.md", TABLE)
    await gm.index_vault_file("t.md", TABLE)
    await _settle()
    assert engine.indexed == []
    assert engine.removed == []


async def test_a_note_that_became_a_table_loses_its_entry(engine):
    gm.schedule_index("t.md", "plain")
    await _settle()
    gm.schedule_index("t.md", TABLE)
    await _settle()
    assert engine.removed == ["t.md"]
    assert engine.indexed == [("t.md", "plain")]
