"""Git-backed vault history/undo, against a throwaway repo."""

from __future__ import annotations

import shutil

import pytest

from platform_core import vault_history as vh

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git required")


@pytest.fixture
def hist(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr(vh, "_VAULT_ROOT", vault)
    monkeypatch.setattr(vh, "_HISTORY_DIR", tmp_path / "hist.git")
    monkeypatch.setattr(vh, "_CURSORS_PATH", tmp_path / "cursors.json")
    state = {"on": True}
    monkeypatch.setattr(vh, "is_enabled", lambda: state["on"])
    monkeypatch.setattr(vh, "_set_enabled", lambda v: state.__setitem__("on", v))
    monkeypatch.setattr(vh, "_reindex_after_undo", lambda paths: None)
    vh.enable()
    return vault


def _write(vault, rel, text, msg=None):
    f = vault / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return vh.record([rel], msg or f"write: {rel}")


def test_enable_creates_bootstrap_commit_and_is_idempotent(hist):
    s = vh.status()
    assert s["repo_exists"] and s["enabled"] and s["commit_count"] == 1
    assert s["last_commit"]["action"] == "enable"
    vh.enable()
    assert vh.status()["commit_count"] == 1


def test_record_returns_sha_and_skips_when_nothing_changed(hist):
    assert _write(hist, "a.md", "one")
    assert vh.record(["a.md"], "write: a.md") is None  # unchanged


def test_record_noop_when_disabled(hist):
    vh.disable()
    (hist / "a.md").write_text("x", encoding="utf-8")
    assert vh.record(["a.md"], "write: a.md") is None
    assert vh.status()["commit_count"] == 1


def test_log_classifies_and_filters_by_path(hist):
    _write(hist, "a.md", "1")
    _write(hist, "b.md", "1", "delete: b.md")
    assert [c.action for c in vh.log()][:2] == ["delete", "write"]
    assert [c.action for c in vh.log("a.md")] == ["write"]


def test_log_rejects_traversal_and_absolute(hist):
    with pytest.raises(ValueError):
        vh.log("../etc/passwd")
    with pytest.raises(ValueError):
        vh.log("/etc/passwd")


def test_log_without_repo_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(vh, "_HISTORY_DIR", tmp_path / "none.git")
    assert vh.log() == []


def test_undo_steps_back_one_version_then_further(hist):
    _write(hist, "n.md", "v1")
    _write(hist, "n.md", "v2")
    _write(hist, "n.md", "v3")
    r = vh.undo("n.md")
    assert r.undone and (hist / "n.md").read_text(encoding="utf-8") == "v2"
    assert r.commit
    assert vh.log("n.md")[0].action == "undo"
    r2 = vh.undo("n.md")
    assert r2.undone and (hist / "n.md").read_text(encoding="utf-8") == "v1"


def test_undo_stops_at_oldest_version(hist):
    _write(hist, "n.md", "v1")
    _write(hist, "n.md", "v2")
    assert vh.undo("n.md").undone
    r = vh.undo("n.md")
    assert not r.undone and r.reason == "no_history"
    assert (hist / "n.md").read_text(encoding="utf-8") == "v1"


@pytest.mark.xfail(strict=True, reason="undo(): UndoResult.paths is [] for a plain content revert "
                   "(before==after and the diff is taken after the undo commit), so "
                   "_reindex_after_undo never re-indexes the restored file (vault_history.py:~411-418)")
def test_undo_reports_modified_path_for_reindex(hist):
    _write(hist, "n.md", "v1")
    _write(hist, "n.md", "v2")
    assert vh.undo("n.md").paths == ["n.md"]


def test_undo_restores_deleted_file(hist):
    _write(hist, "n.md", "content")
    (hist / "n.md").unlink()
    vh.record(["n.md"], "delete: n.md")
    r = vh.undo("n.md")
    assert r.undone and (hist / "n.md").read_text(encoding="utf-8") == "content"


def test_explicit_write_resets_undo_cursor(hist):
    _write(hist, "n.md", "v1")
    _write(hist, "n.md", "v2")
    vh.undo("n.md")
    _write(hist, "n.md", "v4")
    assert vh.undo("n.md").undone
    assert (hist / "n.md").read_text(encoding="utf-8") == "v2"


def test_undo_reasons(hist, monkeypatch):
    assert vh.undo("never.md").reason == "no_history"
    with pytest.raises(ValueError):
        vh.undo("../x")
    vh.disable()
    assert vh.undo("n.md").reason == "disabled"
    vh.enable()
    monkeypatch.setattr(vh, "_repo_exists", lambda: False)
    assert vh.undo("n.md").reason == "no_repo"


def test_undo_folder(hist):
    _write(hist, "d/a.md", "a1")
    _write(hist, "d/a.md", "a2")
    r = vh.undo("d")
    assert r.undone and (hist / "d/a.md").read_text(encoding="utf-8") == "a1"


def test_purge_and_no_repo(hist, tmp_path, monkeypatch):
    assert vh.purge() == {"ok": True}
    monkeypatch.setattr(vh, "_HISTORY_DIR", tmp_path / "missing.git")
    assert vh.purge() == {"ok": False, "reason": "no_repo"}


def test_enable_without_git_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(vh, "_VAULT_ROOT", tmp_path / "v")
    monkeypatch.setattr(vh, "_HISTORY_DIR", tmp_path / "h.git")
    monkeypatch.setattr(vh, "_git_available", lambda: False)
    with pytest.raises(vh.HistoryError):
        vh.enable()


def test_ambient_git_env_does_not_leak(hist, monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "evil"))
    assert _write(hist, "a.md", "x")
    assert not (tmp_path / "evil").exists()
