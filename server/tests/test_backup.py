"""Backup/restore engine: round trip to another path, integrity, tampering and rollback."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path

import pytest

from nexus_platform_server.backup import archive, cli, engine, metadata, restore, retention, settings
from nexus_platform_server.backup.destinations import LocalDestination
from nexus_platform_server.backup.errors import BackupError
from nexus_platform_server.security import fernet_for

SECRET = "root-secret-for-tests"


def _sql(path: Path, *statements: str) -> None:
    db = sqlite3.connect(path)
    for statement in statements:
        db.execute(statement)
    db.commit()
    db.close()


def _query(path: Path, query: str) -> list[tuple]:
    db = sqlite3.connect(path)
    try:
        return db.execute(query).fetchall()
    finally:
        db.close()


def _make_home(home: Path) -> None:
    user = home / "users" / "u1" / ".nexus-platform"
    (user / "vault" / "models").mkdir(parents=True)
    (user / "vault" / "note.md").write_text("hello")
    (user / "models").mkdir()
    (user / "models" / "big.bin").write_text("regenerable")
    (user / "vault" / "models" / "mine.md").write_text("a folder called models")
    (user / "config.toml").write_text(f'[x]\ndir = "{home}/shared-folders/a"\n')
    (home / "logs").mkdir()
    (home / "logs" / "gateway.log").write_text("noise")
    (home / "jwt_secret").write_text(SECRET)
    os.chmod(home / "jwt_secret", 0o600)
    (home / "platform.toml").write_text('[server]\npublic_url = "https://nexus.example"\n')
    os.symlink(home / "users" / "u1", home / "link-to-user")
    encrypted = fernet_for(SECRET).encrypt(b"api-key").decode()
    _sql(
        home / "platform.db",
        "PRAGMA journal_mode=WAL",
        "CREATE TABLE users(id TEXT, home_path TEXT)",
        f"INSERT INTO users VALUES('u1', '{home}/users/u1')",
        "CREATE TABLE providers(api_key_env TEXT, api_key_enc TEXT)",
        f"INSERT INTO providers VALUES('', '{encrypted}')",
        "CREATE TABLE auth_sessions(id TEXT, revoked_at TEXT)",
        "INSERT INTO auth_sessions VALUES('s1', NULL)",
    )


@pytest.fixture
def env(tmp_path: Path):
    home = tmp_path / "old" / "home"
    home.mkdir(parents=True)
    _make_home(home)
    cfg = settings.load(home)
    kit, cfg.age_recipient, cfg.signing_key = metadata.generate_keys()
    cfg.instance_name = "test"
    settings.save(home, cfg)
    return home, kit, LocalDestination(str(tmp_path / "backups"))


def _backup(env, **kwargs):
    home, _kit, dest = env
    engine.create_backup(home, dest, "admin@example.com", **kwargs)
    return engine.list_backups(dest)[0]


def test_round_trip_to_another_path(env, tmp_path: Path) -> None:
    old, kit, dest = env
    meta = _backup(env)
    assert meta["created_by"] == "admin@example.com"
    assert meta["instance"]["public_url"] == "https://nexus.example"
    engine.verify_remote(dest, meta)
    engine.verify_full(dest, meta, kit)

    new = tmp_path / "new" / "home"
    new.mkdir(parents=True)
    restore.stage(new, dest, meta, kit)
    report = restore.apply(new)

    user = new / "users" / "u1" / ".nexus-platform"
    assert (user / "vault" / "note.md").read_text() == "hello"
    assert (user / "vault" / "models" / "mine.md").exists()
    assert not (user / "models").exists()
    assert not (new / "logs").exists()
    assert str(new.resolve()) in (user / "config.toml").read_text()
    assert os.readlink(new / "link-to-user") == f"{new.resolve()}/users/u1"
    assert _query(new / "platform.db", "SELECT home_path FROM users") == [
        (f"{new.resolve()}/users/u1",)
    ]
    assert (new / "jwt_secret").stat().st_mode & 0o777 == 0o600
    assert not (new / ".restore").exists()
    assert report["warnings"] == []


def test_restore_keeps_previous_content_and_caches(env) -> None:
    home, kit, dest = env
    meta = _backup(env)
    note = home / "users" / "u1" / ".nexus-platform" / "vault" / "note.md"
    note.write_text("changed after the backup")
    restore.stage(home, dest, meta, kit)
    report = restore.apply(home, revoke_sessions=True)
    assert note.read_text() == "hello"
    previous = Path(report["previous"])
    assert (previous / "users" / "u1" / ".nexus-platform" / "vault" / "note.md").read_text() == (
        "changed after the backup"
    )
    assert (home / "users" / "u1" / ".nexus-platform" / "models" / "big.bin").exists()
    assert (home / "logs" / "gateway.log").exists()
    assert _query(home / "platform.db", "SELECT revoked_at FROM auth_sessions")[0][0]


def test_failed_doctor_rolls_back(env, monkeypatch: pytest.MonkeyPatch) -> None:
    home, kit, dest = env
    meta = _backup(env)
    note = home / "users" / "u1" / ".nexus-platform" / "vault" / "note.md"
    note.write_text("current")
    restore.stage(home, dest, meta, kit)

    def boom(_home: Path):
        raise BackupError("doctor says no")

    monkeypatch.setattr(restore, "doctor", boom)
    with pytest.raises(BackupError, match="doctor says no"):
        restore.apply(home)
    assert note.read_text() == "current"
    assert (home / "users" / "u1" / ".nexus-platform" / "models" / "big.bin").exists()


def test_database_snapshot_under_concurrent_writes(env, tmp_path: Path) -> None:
    home, kit, dest = env
    _sql(home / "platform.db", "CREATE TABLE ticks(n INTEGER)")
    stop = threading.Event()

    def writer() -> None:
        while not stop.is_set():
            _sql(home / "platform.db", "INSERT INTO ticks VALUES(1)")

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        meta = _backup(env)
    finally:
        stop.set()
        thread.join()
    engine.verify_full(dest, meta, kit)


def test_wrong_kit_and_forged_backup_are_rejected(env) -> None:
    _home, _kit, dest = env
    meta = _backup(env)
    other, _recipient, _private = metadata.generate_keys()
    with pytest.raises(BackupError, match="signature"):
        engine.verify_full(dest, meta, other)


def test_tampered_metadata_is_rejected(env) -> None:
    _home, kit, dest = env
    meta = _backup(env)
    meta["created_by"] = "someone-else"
    with pytest.raises(BackupError, match="signature"):
        engine.check_signature(meta, kit)


@pytest.mark.parametrize("damage", ["truncate", "flip"])
def test_damaged_archive_is_rejected(env, tmp_path: Path, damage: str) -> None:
    home, kit, dest = env
    meta = _backup(env)
    stored = dest.root / (meta["key"] + engine.ARCHIVE_SUFFIX)
    data = bytearray(stored.read_bytes())
    if damage == "truncate":
        data = data[:-10]
    else:
        data[len(data) // 2] ^= 1
    stored.write_bytes(bytes(data))
    with pytest.raises(BackupError):
        engine.verify_remote(dest, meta)
    with pytest.raises(BackupError):
        archive.extract(stored, kit.identity, tmp_path / "out")
    with pytest.raises(BackupError):
        restore.stage(home, dest, meta, kit)
    assert not (home / ".restore").exists()


def test_newer_code_is_refused(env, monkeypatch: pytest.MonkeyPatch) -> None:
    home, kit, dest = env
    meta = _backup(env)
    monkeypatch.setattr(restore.version, "is_newer_than_installed", lambda _code: True)
    with pytest.raises(BackupError, match="newer code"):
        restore.stage(home, dest, meta, kit)


def test_version_comparison() -> None:
    newer = restore.version.is_newer_than_installed
    assert newer({"tag": "v2.0.0"}, {"tag": "v1.9.9"})
    assert not newer({"tag": "v1.0.0"}, {"tag": "v1.0.0"})


@pytest.mark.parametrize("name", ["../x", "/etc/passwd", "a/../../b"])
def test_unsafe_archive_names(name: str) -> None:
    with pytest.raises(BackupError):
        archive._safe_name(name)


def test_upload_without_sidecar_is_not_listed(env) -> None:
    _home, _kit, dest = env
    meta = _backup(env)
    dest.delete(meta["key"] + engine.META_SUFFIX)
    assert engine.list_backups(dest) == []


def test_restore_refused_while_gateway_runs(env) -> None:
    home, _kit, _dest = env
    with restore.gateway_lock(home, exclusive=False):
        with pytest.raises(BackupError, match="running"):
            with restore.gateway_lock(home, exclusive=True):
                pass


def test_cli_end_to_end(env, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, _kit, _dest = env
    out, backups = tmp_path / "kit.txt", tmp_path / "cli-backups"
    base = ["--home", str(home)]
    cli.main([*base, "init", "--rotate", "--kit-out", str(out), "--local-dir", str(backups)])
    cli.main([*base, "create"])
    backup_id = next(backups.rglob("*.meta.json")).name.removesuffix(".meta.json")
    cli.main([*base, "list"])
    cli.main([*base, "verify", backup_id, "--key", str(out)])
    target = tmp_path / "restored"
    cli.main(
        ["--home", str(target), "restore", backup_id, "--dir", str(backups), "--key", str(out), "--yes"]
    )
    assert json.loads(next(backups.rglob("*.meta.json")).read_text())["trigger"] == "manual"
    assert (target / "users" / "u1" / ".nexus-platform" / "vault" / "note.md").exists()
    assert "restored" in capsys.readouterr().out


def test_damaged_file_in_a_vault_does_not_block_restore(env) -> None:
    home, kit, dest = env
    broken = home / "users" / "u1" / ".nexus-platform" / "vault" / "broken.db"
    broken.write_bytes(b"SQLite format 3\x00" + b"garbage" * 50)
    meta = _backup(env)
    assert any("broken.db" in w for w in engine.verify_full(dest, meta, kit)["warnings"])
    restore.stage(home, dest, meta, kit)
    restore.apply(home)
    assert broken.exists()


def test_linked_data_is_archived_and_other_outside_links_warned(env, tmp_path: Path) -> None:
    home, kit, dest = env
    volume = tmp_path / "volume"
    volume.mkdir()
    (volume / "doc.txt").write_text("on another disk")
    os.symlink(volume, home / "shared-folders")
    os.symlink(volume, home / "users" / "u1" / ".nexus-platform" / "vault" / "deep")
    meta = _backup(env)
    assert any("outside the home" in w for w in meta["warnings"])
    new = tmp_path / "linked"
    new.mkdir()
    restore.stage(new, dest, meta, kit)
    restore.apply(new)
    assert not (new / "shared-folders").is_symlink()
    assert (new / "shared-folders" / "doc.txt").read_text() == "on another disk"


def test_unreadable_folder_is_a_warning(env) -> None:
    home, _kit, _dest = env
    locked = home / "users" / "u1" / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert any("locked" in w for w in _backup(env)["warnings"])
    finally:
        locked.chmod(0o700)


def test_full_disk_never_costs_history_without_a_limit_that_helps(env) -> None:
    home, _kit, dest = env
    for _ in range(4):
        _backup(env)
    me = settings.load(home).instance_id
    assert retention.free_space(dest, {}, me, 10**15, 0) == []
    assert retention.free_space(dest, {"max_bytes": 10**15}, me, 10**15, 0) == []
    assert len(engine.list_backups(dest)) == 4


def test_local_destination_inside_data_is_refused(env) -> None:
    home, _kit, _dest = env
    settings.check_local_path(home, home / "backups")
    for bad in (home, home / "shared-folders" / "_b", home.parent):
        with pytest.raises(BackupError):
            settings.check_local_path(home, bad)


def test_restore_keeps_this_hosts_backup_keys(env) -> None:
    home, kit, dest = env
    meta = _backup(env)
    cfg = settings.load(home)
    _new_kit, cfg.age_recipient, cfg.signing_key = metadata.generate_keys()
    settings.save(home, cfg)
    restore.stage(home, dest, meta, kit)
    restore.apply(home)
    assert settings.load(home).age_recipient == cfg.age_recipient
