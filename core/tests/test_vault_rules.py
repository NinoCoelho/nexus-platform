# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Vault governance: names, taxonomy, metadata — and the one-off migration."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
import yaml

import platform_core.vault as vault
from platform_core import vault_rules as vr
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.tools import vault_tool
from platform_core.vault_migrate import migrate_vault

TODAY = dt.date(2026, 12, 14)
SID = "8dc8d3c722a849fcb2deaf9bc07fcbe1"


def _fm(text: str) -> dict:
    assert text.startswith("---\n")
    return yaml.safe_load(text[4 : text.index("\n---", 4)])


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    return tmp_path


# ── names ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("research/Benefícios TekStream 2027.md", "research/beneficios-tekstream-2027.md"),
        ("notes/Ação  de   Graças", "notes/acao-de-gracas.md"),
        ("Docs/Relatório_Final.CSV", "docs/relatorio_final.csv"),
        ("areas/Reforma da Casa/orçamento.md", "areas/reforma-da-casa/orcamento.md"),
    ],
)
def test_slugify_path(raw: str, want: str) -> None:
    assert vr.slugify_path(raw) == want


def test_slugify_rejects_escape() -> None:
    with pytest.raises(ValueError):
        vr.slugify_path("../etc/passwd")


# ── taxonomy ─────────────────────────────────────────────────────────────

def test_known_root_kept(root: Path) -> None:
    d = vr.apply_write_rules("research/x.md", "# X", vault_root=root, today=TODAY)
    assert d.path == "research/x.md" and d.corrected_from is None


def test_unknown_root_goes_to_inbox_with_suggestion(root: Path) -> None:
    d = vr.apply_write_rules("pesquisas/plano.md", "# P", vault_root=root, today=TODAY)
    assert d.path == "inbox/pesquisas/plano.md"
    assert d.corrected_from == "pesquisas/plano.md"
    assert d.suggestion == "research"


def test_file_at_root_goes_to_inbox(root: Path) -> None:
    d = vr.apply_write_rules("ideia.md", "# I", vault_root=root, today=TODAY)
    assert d.path == "inbox/ideia.md"


@pytest.mark.parametrize("path", ["uploads/a.md", "projects/master/x.md", "sessions/a.md", "_system/x.md", "Calendars/x.md", ".tool-cache/x.md"])
def test_reserved_root_refused(root: Path, path: str) -> None:
    with pytest.raises(vr.ReservedPathError):
        vr.apply_write_rules(path, "x", vault_root=root, today=TODAY)


def test_user_created_folder_accepted(root: Path) -> None:
    (root / "receitas").mkdir()
    d = vr.apply_write_rules("receitas/bolo.md", "# Bolo", vault_root=root, today=TODAY)
    assert d.path == "receitas/bolo.md"


def test_extra_roots_from_rules_file(root: Path) -> None:
    vr.ensure_rules_file(root)
    rules = root / vr.RULES_FILE
    rules.write_text(rules.read_text(encoding="utf-8").replace("extra_roots: []", "extra_roots: [Viagens]"), encoding="utf-8")
    d = vr.apply_write_rules("viagens/lisboa.md", "# Lisboa", vault_root=root, today=TODAY)
    assert d.path == "viagens/lisboa.md"


def test_structural_files_written_verbatim(root: Path) -> None:
    board = "---\nkanban-plugin: basic\n---\n\n## A fazer\n"
    d = vr.apply_write_rules("Apps/Meu Quadro.md", board, vault_root=root, today=TODAY)
    assert d.path == "Apps/Meu Quadro.md" and d.content == board


# ── metadata ─────────────────────────────────────────────────────────────

def test_frontmatter_completed(root: Path) -> None:
    d = vr.apply_write_rules(
        "research/x.md", "# Benefícios 2027\n\ncorpo", vault_root=root, source="conversation:abc", today=TODAY
    )
    fm = _fm(d.content)
    assert fm["title"] == "Benefícios 2027"
    assert fm["tags"] == []
    assert fm["created"] == fm["updated"] == "2026-12-14"
    assert fm["source"] == "conversation:abc"
    assert d.content.rstrip().endswith("corpo")


def test_frontmatter_keeps_writer_fields_and_normalizes_tags(root: Path) -> None:
    text = "---\ntitle: Meu título\ntags: ['#Saúde', 'Plano B', saude, a, b, c, d, e]\nautor: Ana\n---\n\ncorpo"
    fm = _fm(vr.apply_write_rules("notes/x.md", text, vault_root=root, today=TODAY).content)
    assert fm["title"] == "Meu título"
    assert fm["autor"] == "Ana"
    assert fm["tags"] == ["saude", "plano-b", "a", "b", "c", "d"]


def test_overwrite_preserves_created_and_source(root: Path) -> None:
    (root / "notes").mkdir()
    (root / "notes" / "x.md").write_text(
        "---\ntitle: X\ncreated: '2026-01-02'\nsource: conversation:old\n---\n\nv1", encoding="utf-8"
    )
    fm = _fm(vr.apply_write_rules("notes/x.md", "# X\n\nv2", vault_root=root, source="conversation:new", today=TODAY).content)
    assert fm["created"] == "2026-01-02"
    assert fm["updated"] == "2026-12-14"
    assert fm["source"] == "conversation:old"


# ── the tool ─────────────────────────────────────────────────────────────

def _write(path: str, content: str = "# T\n\nc") -> dict:
    token = CURRENT_SESSION_ID.set(SID)
    try:
        return json.loads(vault_tool._tool_vault_write({"path": path, "content": content}))
    finally:
        CURRENT_SESSION_ID.reset(token)


def test_tool_corrects_and_warns(root: Path) -> None:
    out = _write("Coisas/Minha Nota")
    assert out["ok"] and out["path"] == "inbox/coisas/minha-nota.md"
    assert out["corrected_from"] == "coisas/minha-nota.md"
    assert "inbox/" in out["warning"]
    assert out["link"] == "vault://inbox/coisas/minha-nota.md"
    assert (root / vr.RULES_FILE).is_file()


def test_tool_refuses_reserved(root: Path) -> None:
    out = _write("uploads/x.md")
    assert out["ok"] is False and "reservada" in out["error"]


def test_tool_records_source(root: Path) -> None:
    out = _write("research/Benefícios.md")
    assert out["path"] == "research/beneficios.md"
    fm = _fm((root / out["path"]).read_text(encoding="utf-8"))
    assert fm["source"] == f"conversation:{SID}"
    assert isinstance(out["known_tags"], list)


# ── migration ────────────────────────────────────────────────────────────

def test_migration_moves_respects_conflicts_and_exports(tmp_path: Path) -> None:
    s = tmp_path / "sessions" / SID
    (s / "research").mkdir(parents=True)
    (s / "research" / "t.md").write_text("# T\n\ncorpo", encoding="utf-8")
    (s / "memory").mkdir()
    (s / "memory" / "dup.md").write_text("velho", encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "dup.md").write_text("já existe", encoding="utf-8")
    (tmp_path / "sessions" / "minha-conversa-12345678.md").write_text("export", encoding="utf-8")

    dry = migrate_vault(tmp_path, apply=False, today=TODAY)
    assert dry.moved == [(f"sessions/{SID}/research/t.md", "research/t.md")]
    assert not (tmp_path / "research").exists()

    rep = migrate_vault(tmp_path, apply=True, today=TODAY)
    assert rep.conflicts == [(f"sessions/{SID}/memory/dup.md", "memory/dup.md")]
    fm = _fm((tmp_path / "research" / "t.md").read_text(encoding="utf-8"))
    assert fm["source"] == f"conversation:{SID}" and fm["title"] == "T"
    assert (tmp_path / "memory" / "dup.md").read_text(encoding="utf-8") == "já existe"
    assert (s / "memory" / "dup.md").exists()  # conflict stays put
    assert not (s / "research").exists()  # emptied folder removed
    assert (tmp_path / "sessions" / "minha-conversa-12345678.md").exists()


# ── vault:// paths and data apps ─────────────────────────────────────────

def test_vault_read_accepts_vault_scheme(root: Path) -> None:
    """Compaction stubs say "read the vault:// link"; that must work."""
    (root / ".tool-cache").mkdir()
    (root / ".tool-cache" / "call_1.json").write_text('{"x": 1}', encoding="utf-8")
    out = json.loads(vault_tool._tool_vault_read({"path": "vault://.tool-cache/call_1.json"}))
    assert out["ok"] is True and '"x": 1' in out["content"]
    assert out["path"] == ".tool-cache/call_1.json"


def test_vault_write_accepts_vault_scheme(root: Path) -> None:
    out = json.loads(vault_tool._tool_vault_write({"path": "vault://notes/x.md", "content": "# X\n"}))
    assert out["ok"] is True and out["path"] == "notes/x.md"
    assert (root / "notes" / "x.md").exists()


def test_data_app_flow_lists_in_apps(root: Path) -> None:
    from platform_core import vault_datatable_index as idx
    from platform_core.tools.datatable_tool import handle_datatable_tool

    schema = {"title": "Planos", "fields": [
        {"name": "plano", "kind": "text"}, {"name": "premio", "kind": "number"}]}
    # No extension and the vault:// form — both used to produce an invisible table.
    out = json.loads(handle_datatable_tool(
        {"action": "create_table", "path": "vault://apps/beneficios-2027/planos", "schema": schema}))
    assert out["ok"] is True and out["path"] == "apps/beneficios-2027/planos.md"
    out = json.loads(handle_datatable_tool({"action": "add_rows", "path": "apps/beneficios-2027/planos.md",
                                            "rows": [{"plano": "OAP", "premio": 120}, {"plano": "HDHP", "premio": 60}]}))
    assert out["ok"] is True
    idx.invalidate_cache()
    dbs = idx.list_databases()
    assert [d["folder"] for d in dbs] == ["apps/beneficios-2027"]
    assert dbs[0]["table_count"] == 1
    tables = idx.list_tables_in_folder("apps/beneficios-2027")
    assert tables[0]["row_count"] == 2


def test_apps_is_a_known_root(root: Path) -> None:
    d = vr.apply_write_rules("apps/Meu App/notas.md", "# n\n", vault_root=root, today=TODAY)
    assert d.path == "apps/meu-app/notas.md" and d.corrected_from is None


def test_overwrite_takes_title_from_new_h1(root: Path) -> None:
    first = vr.ensure_frontmatter("# Copilot Bridge\n", path="notes/x.md", source=None, today=TODAY)
    again = vr.ensure_frontmatter("# (anulado)\n", path="notes/x.md", source=None, today=TODAY, previous=first)
    assert _fm(again)["title"] == "(anulado)"
    kept = vr.ensure_frontmatter("sem título\n", path="notes/x.md", source=None, today=TODAY, previous=first)
    assert _fm(kept)["title"] == "Copilot Bridge"
