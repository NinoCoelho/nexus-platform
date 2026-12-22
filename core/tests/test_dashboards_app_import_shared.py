"""Importing an app widget from a shared folder (Shared/<name>/...) into a dashboard."""
from platform_core import shared_mounts
from platform_core.dashboards import app_import


def test_app_root_and_table_resolve_in_shared_mount(tmp_path, monkeypatch):
    v, sh = tmp_path / "v", tmp_path / "sh"
    v.mkdir(); sh.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (sh / "ordens.md").write_text("x")
    shared_mounts.set_mounts({"Radar": {"path": str(sh), "role": "reader"}})
    try:
        rel, real = app_import.app_root(v, "Shared/Radar")
        assert rel == "Shared/Radar" and real == sh.resolve()
        assert app_import._resolve_table(v, "Shared/Radar", ["ordens"]) == "Shared/Radar/ordens.md"
        assert not app_import.root_escape(v, sh / "ordens.md")
        assert app_import.root_escape(v, tmp_path / "elsewhere")
    finally:
        shared_mounts.set_mounts({})
