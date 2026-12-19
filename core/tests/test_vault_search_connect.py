# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""FTS5 index behaviour that must survive any change to how connections are opened."""

import pytest

from platform_core import vault_search as vs


@pytest.fixture
def idx(tmp_path, monkeypatch):
    monkeypatch.setattr(vs, "_INDEX_PATH", tmp_path / "sub" / "idx.sqlite")
    monkeypatch.setattr(vs, "_VAULT_ROOT", tmp_path / "vault")
    return tmp_path / "sub" / "idx.sqlite"


def test_index_is_searchable(idx):
    vs.index_path("a/note.md", "hello quarterly budget")
    vs.index_path("b/other.md", "unrelated words")
    assert [r["path"] for r in vs.search("budget")] == ["a/note.md"]


def test_upsert_and_remove(idx):
    vs.index_path("a.md", "alpha")
    vs.index_path("a.md", "beta")
    assert vs.search("alpha") == []
    assert len(vs.search("beta")) == 1
    vs.remove_path("a.md")
    assert vs.is_empty()


def test_recreates_schema_if_index_deleted(idx):
    vs.index_path("a.md", "alpha")
    for suffix in ("", "-wal", "-shm"):
        p = idx.with_name(idx.name + suffix)
        p.unlink(missing_ok=True)
    assert vs.is_empty()
    vs.index_path("a.md", "alpha")
    assert len(vs.search("alpha")) == 1


def test_rebuild_from_disk_still_incremental(idx, tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    (root / "x.md").write_text("gateway latency", encoding="utf-8")
    assert vs.rebuild_from_disk(full=True) == 1
    assert vs.rebuild_from_disk() == 1
    (root / "x.md").unlink()
    assert vs.rebuild_from_disk() == 0
    assert vs.is_empty()
