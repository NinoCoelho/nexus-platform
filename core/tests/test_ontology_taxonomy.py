# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Hierarchy (parent) in the ontology store + deterministic taxonomy suggestions."""

from __future__ import annotations

import pytest

from platform_core.agent import ontology_store as os_mod
from platform_core.agent.graphrag_manager import _taxonomy
from platform_core.agent.ontology_store import OntologyStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    # Bypass the vault module: write straight to disk.
    def _write(self, filename, content):
        self._dir.mkdir(parents=True, exist_ok=True)
        (self._dir / filename).write_text(content, encoding="utf-8")

    monkeypatch.setattr(OntologyStore, "_write_text_via_vault", _write)
    st = OntologyStore(tmp_path)
    st.seed_if_empty(["person", "project", "technology", "concept"], ["uses"], True)
    return st


def test_legacy_csv_without_parent_column_loads(store):
    (store.directory / os_mod.ENTITY_TYPES_FILE).write_text(
        "type,description,prototypes_en,prototypes_pt\nperson,,,\nproject,,,\n", encoding="utf-8")
    snap = store.load()
    assert [t.parent for t in snap.entity_types] == ["", ""]


def test_add_type_with_parent_and_ancestors(store):
    store.add_type("software_project", parent="project")
    store.add_type("open_source_project", parent="software_project")
    snap = store.load()
    assert snap.ancestors("open_source_project") == ["software_project", "project"]
    assert set(snap.descendants("project")) == {"software_project", "open_source_project"}


def test_cycle_and_missing_parent_rejected(store):
    store.add_type("software_project", parent="project")
    with pytest.raises(ValueError, match="cycle"):
        store.update_type("project", parent="software_project")
    with pytest.raises(ValueError, match="own parent"):
        store.update_type("project", parent="project")
    with pytest.raises(ValueError, match="does not exist"):
        store.add_type("x_thing", parent="nope")


def test_remove_type_reparents_children(store):
    store.add_type("software_project", parent="project")
    store.add_type("open_source_project", parent="software_project")
    store.remove_type("software_project")
    assert store.load().parent_of("open_source_project") == "project"


def test_update_parent_clear(store):
    store.add_type("software_project", parent="project")
    store.update_type("software_project", parent="")
    assert store.load().parent_of("software_project") == ""


def test_suggest_orphans_with_parent(store):
    snap = store.load()
    out = _taxonomy.suggest(snap, {
        "person": 10, "Software Project": 7, "programming_languages": 3, "weather": 2, "": 5,
    })
    by = {p["type"]: p for p in out}
    assert "person" not in by  # already in the ontology
    assert by["software_project"]["parent"] == "project"
    assert by["software_project"]["count"] == 7
    assert by["weather"]["parent"] == ""  # new root, no close match
    assert out[0]["type"] == "software_project"  # most entities first


def test_suggest_never_writes(store):
    before = (store.directory / os_mod.ENTITY_TYPES_FILE).read_text(encoding="utf-8")
    _taxonomy.suggest(store.load(), {"software_project": 4})
    assert (store.directory / os_mod.ENTITY_TYPES_FILE).read_text(encoding="utf-8") == before


def test_build_tree_counts(store):
    store.add_type("software_project", parent="project")
    tree = _taxonomy.build_tree(store.load(), {"project": 2, "software_project": 5})
    proj = next(n for n in tree if n["type"] == "project")
    assert proj["count"] == 2 and proj["total"] == 7
    assert proj["children"][0]["type"] == "software_project"
