# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""DashboardService + model: slug stability, updated_at, widget type registry."""

from __future__ import annotations

import re

import pytest

from platform_core.dashboards import DashboardError, DashboardService, load_yaml
from platform_core.dashboards import widgets as reg


@pytest.fixture
def svc(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    (vault / "nota.md").write_text("# Olá\nconteúdo", encoding="utf-8")
    (vault / "dados.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    (vault / "board.md").write_text(
        "---\nkanban-plugin: basic\n---\n\n## Todo\n\n- [ ] tarefa 1\n", encoding="utf-8"
    )
    return DashboardService(lambda: vault)


NOTE = {"id": "n1", "type": "note", "source": "nota.md", "x": 0, "y": 0, "w": 4, "h": 2}


def test_create_generates_slug_from_title(svc):
    d = svc.create("Vendas Março Ação")
    assert re.fullmatch(r"vendas-marco-acao-[a-z0-9]{6}", d.slug)
    assert d.updated_at.endswith("Z")
    assert svc.get(d.id).slug == d.slug


def test_slug_immutable_on_save_even_if_yaml_carries_another(svc):
    d = svc.create("Vendas")
    slug = d.slug
    text = svc.get_text(d.id).replace(slug, "hack-abcdef").replace("title: Vendas", "title: Outro nome")
    saved = svc.save(d.id, text)
    assert saved.title == "Outro nome" and saved.slug == slug
    # yaml without slug at all (agent rewrite) keeps it too
    text2 = "id: vendas\ntitle: Sem slug\nwidgets: []\n"
    assert svc.save(d.id, text2).slug == slug
    # republish through widget edits
    svc.add_widget(d.id, NOTE)
    svc.update_widget(d.id, "n1", {"x": 3})
    svc.set_access(d.id, {"mode": "public"}, "ui")
    assert svc.get(d.id).slug == slug


def test_regenerate_slug_is_the_only_way_to_change_it(svc):
    d = svc.create("Vendas")
    new = svc.regenerate_slug(d.id)
    assert new.slug != d.slug and new.slug.startswith("vendas-")
    assert svc.get(d.id).slug == new.slug


def test_slug_survives_invalid_stored_file(svc):
    d = svc.create("Vendas")
    p = svc._path(d.id)
    p.write_text(p.read_text(encoding="utf-8") + "\nwidgets: oops\n", encoding="utf-8")
    assert svc.save(d.id, "id: vendas\ntitle: V\n").slug == d.slug


def test_updated_at_moves_on_layout_and_data_not_on_title_or_noop(svc):
    d = svc.create("Vendas")
    t0 = d.updated_at
    t1 = svc.add_widget(d.id, NOTE).updated_at
    assert t1 > t0
    t2 = svc.update_widget(d.id, "n1", {"x": 5, "y": 1}).updated_at
    assert t2 > t1
    assert svc.update_widget(d.id, "n1", {"x": 5}).updated_at == t2  # no-op
    t3 = svc.set_data(d.id, "n1", {"v": 1}).updated_at
    assert t3 > t2
    assert svc.set_data(d.id, "n1", {"v": 1}).updated_at == t3  # same data
    t4 = svc.set_data(d.id, "n1", {"v": 2}).updated_at
    assert t4 > t3
    text = svc.get_text(d.id).replace("title: Vendas", "title: Vendas 2")
    assert svc.save(d.id, text).updated_at == t4  # title only
    assert svc.set_access(d.id, {"mode": "restricted", "groups": ["g1"]}).updated_at == t4
    assert svc.remove_widget(d.id, "n1").updated_at > t4


def test_save_with_layout_change_bumps(svc):
    d = svc.create("V")
    svc.add_widget(d.id, NOTE)
    t = svc.get(d.id).updated_at
    text = svc.get_text(d.id).replace("x: 0", "x: 7")
    assert svc.save(d.id, text).updated_at > t


def test_every_planned_type_now_has_a_handler():
    assert reg.PLANNED == frozenset()
    assert {"kpi", "bar", "line", "area", "pie", "donut", "table", "datatable", "calendar", "text", "image"} <= reg.ACCEPTED


def test_unknown_type_and_bad_fields_rejected(svc):
    with pytest.raises(DashboardError) as e:
        load_yaml(
            "id: a\ntitle: A\nwidgets:\n"
            "  - {id: w, type: nope, source: x.md}\n"
            "  - {id: v, type: note, source: ../etc/passwd}\n"
            "  - {id: u, type: note, source: n.md, w: 0}\n"
            "access: {mode: world}\n"
        )
    msg = " | ".join(e.value.errors)
    assert "desconhecido" in msg and "fora do vault" in msg and "'w'" in msg and "access.mode" in msg


def test_duplicate_widget_id_rejected(svc):
    d = svc.create("V")
    svc.add_widget(d.id, NOTE)
    with pytest.raises(DashboardError):
        svc.add_widget(d.id, NOTE)


def test_add_widget_autogenerates_id(svc):
    d = svc.create("V")
    d = svc.add_widget(d.id, {"type": "note", "source": "nota.md"})
    assert d.widgets[0].id == "note-1"


def test_real_widget_handlers(svc):
    d = svc.create("V")
    svc.add_widget(d.id, NOTE)
    svc.add_widget(d.id, {"id": "c1", "type": "csv", "source": "dados.csv", "config": {"limit": 1}})
    svc.add_widget(d.id, {"id": "k1", "type": "kanban", "source": "board.md"})
    n = svc.resolve_widget(d.id, "n1")
    assert n["ok"] and "conteúdo" in n["markdown"]
    c = svc.resolve_widget(d.id, "c1")
    assert c["ok"] and c["columns"] == ["a", "b"] and len(c["rows"]) == 1 and c["total_rows"] == 2
    k = svc.resolve_widget(d.id, "k1")
    assert k["ok"] and k["board"]["lanes"][0]["cards"][0]["title"] == "tarefa 1"


def test_handlers_report_errors_clearly(svc):
    assert reg.resolve("note", "nao-existe.md", {})["ok"] is False
    assert reg.resolve("note", "nota.csv", {})["ok"] is False
    assert reg.resolve("note", "../fora.md", {})["ok"] is False
    assert "não é um board" in reg.resolve("kanban", "nota.md", {})["error"]
    assert reg.resolve("zzz", None, {})["ok"] is False


def test_list_and_delete(svc):
    a = svc.create("Alpha")
    svc.create("Beta")
    assert {i["title"] for i in svc.list()} == {"Alpha", "Beta"}
    svc.delete(a.id)
    assert [i["title"] for i in svc.list()] == ["Beta"]
    with pytest.raises(FileNotFoundError):
        svc.get(a.id)


def test_save_id_must_match_filename(svc):
    with pytest.raises(DashboardError):
        svc.save("abc", "id: other\ntitle: T\n")


def _snap_title(svc, did, wid):
    from platform_core.dashboards.snapshot import build_snapshot
    return next(x["title"] for x in build_snapshot(svc.get(did))["widgets"] if x["id"] == wid)


def test_widget_title_persists_on_add_and_patch(svc):
    d = svc.create("Painel")
    svc.add_widget(d.id, {**NOTE, "id": "nota", "title": "Status", "source": "nota.md"})
    assert "Status" in svc.get_text(d.id)  # persisted in the YAML
    assert svc.get(d.id).widgets[0].config["title"] == "Status"
    assert _snap_title(svc, d.id, "nota") == "Status"
    svc.update_widget(d.id, "nota", {"title": "Novo"})
    assert "Novo" in svc.get_text(d.id) and "Status" not in svc.get_text(d.id)
    assert svc.get(d.id).widgets[0].config["title"] == "Novo"
    assert _snap_title(svc, d.id, "nota") == "Novo"


def test_widget_without_title_falls_back_to_id(svc):
    d = svc.create("Painel")
    svc.add_widget(d.id, {**NOTE, "id": "sem-titulo"})
    assert _snap_title(svc, d.id, "sem-titulo") == "sem-titulo"
