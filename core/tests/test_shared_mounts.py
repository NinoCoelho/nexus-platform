# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared-folder mounts in the vault: Shared/<name>/ resolution, roles, containment."""

from __future__ import annotations

from pathlib import Path

import pytest

import platform_core.shared_mounts as sm
import platform_core.vault as vault


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "vault"
    home.mkdir()
    shared = tmp_path / "folders" / "status"
    shared.mkdir(parents=True)
    (tmp_path / "secret.md").write_text("nope", encoding="utf-8")
    monkeypatch.setattr(vault, "_VAULT_ROOT", home)
    monkeypatch.setattr(vault, "_post_write_hooks", lambda *a, **k: None)
    sm.set_mounts({"Status Report": {"path": str(shared), "role": "editor"}})
    yield home, shared, tmp_path
    sm.set_mounts({})


def test_editor_writes_and_reads_through_mount(env):
    _, shared, _ = env
    vault.write_file("Shared/Status Report/a.md", "hello")
    assert (shared / "a.md").read_text(encoding="utf-8") == "hello"
    assert vault.read_file("Shared/Status Report/a.md")["content"] == "hello"
    assert vault.read_file("vault://Shared/Status Report/a.md")["content"] == "hello"


def test_reader_cannot_write_delete_or_move(env):
    _, shared, _ = env
    (shared / "a.md").write_text("x", encoding="utf-8")
    sm.set_mounts({"Status Report": {"path": str(shared), "role": "reader"}})
    assert vault.read_file("Shared/Status Report/a.md")["content"] == "x"
    for call in (
        lambda: vault.write_file("Shared/Status Report/b.md", "y"),
        lambda: vault.write_file_bytes("Shared/Status Report/b.bin", b"y"),
        lambda: vault.delete("Shared/Status Report/a.md"),
        lambda: vault.move("Shared/Status Report/a.md", "Shared/Status Report/c.md"),
        lambda: vault.create_folder("Shared/Status Report/sub"),
        lambda: vault.assert_vault_writable("Shared/Status Report/a.md"),
    ):
        with pytest.raises(PermissionError):
            call()


def test_traversal_out_of_mount_is_refused(env):
    with pytest.raises(ValueError):
        vault.read_file("Shared/Status Report/../../secret.md")
    with pytest.raises(ValueError):
        vault.write_file("Shared/Status Report/../../x.md", "no")


def test_symlink_escape_is_refused(env):
    _, shared, tmp = env
    (shared / "link").symlink_to(tmp)
    with pytest.raises(ValueError):
        vault.read_file("Shared/Status Report/link/secret.md")


def test_mount_root_cannot_be_deleted_or_moved(env):
    with pytest.raises(PermissionError):
        vault.delete("Shared/Status Report", recursive=True)
    with pytest.raises(PermissionError):
        vault.move("Shared/Status Report", "elsewhere")


def test_unmounted_shared_name_cannot_be_created_silently(env):
    home, _, _ = env
    with pytest.raises(PermissionError, match="request_access"):
        vault.write_file("Shared/Mine/n.md", "personal")
    with pytest.raises(PermissionError):
        vault.create_folder("Shared/Mine")
    assert not (home / "Shared").exists()


def test_existing_personal_shared_folder_keeps_working(env):
    home, _, _ = env
    (home / "Shared" / "Old").mkdir(parents=True)
    vault.write_file("Shared/Old/n.md", "personal")
    assert (home / "Shared" / "Old" / "n.md").read_text(encoding="utf-8") == "personal"


def test_tree_lists_mount_under_shared_prefix(env):
    _, shared, _ = env
    (shared / "sub").mkdir()
    (shared / "sub" / "t.md").write_text("t", encoding="utf-8")
    paths = {e.path for e in vault.list_tree()}
    assert {"Shared", "Shared/Status Report", "Shared/Status Report/sub",
            "Shared/Status Report/sub/t.md"} <= paths


def test_recursive_delete_inside_mount(env):
    _, shared, _ = env
    (shared / "d").mkdir()
    (shared / "d" / "f.md").write_text("f", encoding="utf-8")
    vault.delete("Shared/Status Report/d", recursive=True)
    assert not (shared / "d").exists()


def test_set_mounts_rejects_bad_names_and_roles():
    sm.set_mounts({"../x": {"path": "/tmp", "role": "editor"},
                   "ok": {"path": "/tmp", "role": "root"},
                   "fine": {"path": "/tmp", "role": "reader"}})
    try:
        assert set(sm.mounts()) == {"fine"}
    finally:
        sm.set_mounts({})


# --- concurrent edits of one shared file --------------------------------------


def _add_cards(home: str, spec: dict, tag: int, n: int) -> None:
    """Child process: its own mount view of the same shared board (like another user's worker)."""
    import platform_core.vault as v
    from platform_core import vault_kanban

    v._VAULT_ROOT = Path(home)
    v._post_write_hooks = lambda *a, **k: None
    sm.set_mounts(spec)
    for i in range(n):
        vault_kanban.add_card("Shared/Status Report/b.md", "todo", f"c{tag}-{i}")


def test_concurrent_card_edits_from_two_processes_do_not_lose_updates(env) -> None:
    import multiprocessing as mp

    from platform_core import vault_kanban

    home, shared, _ = env
    vault_kanban.create_empty("Shared/Status Report/b.md", "B")
    spec = sm.mounts()
    n = 10
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_add_cards, args=(str(home), spec, i, n)) for i in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(90)
        assert p.exitcode == 0
    board = vault_kanban.read_board("Shared/Status Report/b.md")
    assert sum(len(lane.cards) for lane in board.lanes) == 2 * n


def test_lock_is_a_noop_for_personal_paths_and_reentrant(env) -> None:
    _, shared, tmp = env
    with sm.file_lock("notes/a.md"):
        pass
    with sm.file_lock("Shared/Status Report/a.md"):
        with sm.file_lock("Shared/Status Report/a.md"):
            pass
    assert not (shared / ".locks").exists()
    assert (shared.parent / ".locks").is_dir()


# --- full-text search sees mounts, and forgets revoked ones --------------------


def test_search_indexes_mounts_and_hides_revoked_folders(env, monkeypatch) -> None:
    import platform_core.home as home_mod
    import platform_core.vault_search as vs

    home, shared, tmp = env
    monkeypatch.setattr(home_mod, "vault_root", lambda: home)
    monkeypatch.setattr(vs, "_VAULT_ROOT", home)
    monkeypatch.setattr(vs, "_INDEX_PATH", tmp / "fts.db")
    (shared / "weekly.md").write_text("quarterly closing checklist zebra", encoding="utf-8")  # written by someone else
    (home / "mine.md").write_text("private zebra note", encoding="utf-8")
    vs.rebuild_from_disk(full=True)
    paths = {h["path"] for h in vs.search("zebra")}
    assert paths == {"Shared/Status Report/weekly.md", "mine.md"}
    sm.set_mounts({})  # access revoked: stale rows must not leak before the next rebuild
    assert {h["path"] for h in vs.search("zebra")} == {"mine.md"}
    vs.rebuild_from_disk()
    assert {h["path"] for h in vs.search("zebra")} == {"mine.md"}
