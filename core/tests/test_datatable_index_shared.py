"""Apps list must pick up tables another user writes into a mounted shared folder."""
import time

from platform_core import shared_mounts, vault_datatable, vault_datatable_index as idx


def test_shared_table_appears_after_foreign_write(tmp_path, monkeypatch):
    v, sh = tmp_path / "v", tmp_path / "sh"
    v.mkdir(); sh.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    monkeypatch.setattr(idx, "_CACHE_PATH", tmp_path / "cache.json")
    idx.invalidate_cache()
    clock = [time.time()]
    monkeypatch.setattr(idx.time, "time", lambda: clock[0])
    shared_mounts.set_mounts({"Ops": {"path": str(sh), "role": "reader"}})
    try:
        assert idx.list_databases() == []  # cached, empty
        # the owner (another worker) creates the table directly in the mount dir
        shared_mounts.set_mounts({"Ops": {"path": str(sh), "role": "editor"}})
        vault_datatable.create_table("Shared/Ops/ordens.md", {"title": "Ordens", "fields": [{"name": "n", "kind": "text"}]})
        shared_mounts.set_mounts({"Ops": {"path": str(sh), "role": "reader"}})
        assert idx.list_databases() == []  # still within TTL
        clock[0] += idx._SHARED_TTL_S + 1
        assert [d["folder"] for d in idx.list_databases()] == ["Shared/Ops"]
    finally:
        shared_mounts.set_mounts({})
        idx.invalidate_cache()
