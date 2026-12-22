# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""workspace_transfer: sandbox(/workspace) <-> vault copy, server-side."""

import json

import pytest

from platform_core.tools import workspace_transfer_tool as wt


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    ws = tmp_path / "terminal-workspace"
    vault = tmp_path / "vault"
    ws.mkdir()
    vault.mkdir()
    monkeypatch.setenv("NEXUS_TERMINAL_WORKSPACE", str(ws))
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    return ws, vault


def _run(**a):
    return json.loads(wt.handle_workspace_transfer(a))


def test_to_vault_copies_binary_intact(dirs):
    ws, vault = dirs
    blob = bytes(range(256)) * 50
    (ws / "deck.pptx").write_bytes(blob)
    r = _run(direction="to_vault", workspace_path="/workspace/deck.pptx", vault_path="decks/deck.pptx")
    assert r["ok"] and r["bytes"] == len(blob) and r["link"] == "vault://decks/deck.pptx"
    assert (vault / "decks" / "deck.pptx").read_bytes() == blob
    assert not list(vault.rglob("*.part"))


def test_to_workspace_roundtrip(dirs):
    ws, vault = dirs
    (vault / "in.zip").write_bytes(b"PK\x03\x04binary")
    r = _run(direction="to_workspace", workspace_path="sub/in.zip", vault_path="in.zip")
    assert r["ok"] and r["workspace_path"] == "/workspace/sub/in.zip"
    assert (ws / "sub" / "in.zip").read_bytes() == b"PK\x03\x04binary"


def test_rejects_escape_from_workspace_and_vault(dirs, tmp_path):
    ws, vault = dirs
    (tmp_path / "secret.txt").write_text("x")
    for p in ("../secret.txt", "/etc/passwd", "a/../../secret.txt"):
        r = _run(direction="to_vault", workspace_path=p, vault_path="o.txt")
        assert not r["ok"], p
    (ws / "f.txt").write_text("hi")
    r = _run(direction="to_vault", workspace_path="f.txt", vault_path="../escape.txt")
    assert not r["ok"] and not (tmp_path / "escape.txt").exists()


def test_symlink_out_of_workspace_is_refused(dirs, tmp_path):
    ws, _ = dirs
    (tmp_path / "secret.txt").write_text("x")
    (ws / "link.txt").symlink_to(tmp_path / "secret.txt")
    r = _run(direction="to_vault", workspace_path="link.txt", vault_path="o.txt")
    assert not r["ok"]


def test_missing_source_and_no_workspace(dirs, monkeypatch, tmp_path):
    r = _run(direction="to_vault", workspace_path="nope.pptx", vault_path="o.pptx")
    assert not r["ok"] and "not found" in r["error"]
    monkeypatch.setenv("NEXUS_TERMINAL_WORKSPACE", str(tmp_path / "absent"))
    r = _run(direction="to_vault", workspace_path="a", vault_path="o")
    assert not r["ok"] and "satellite" in r["error"]


def test_size_limit(dirs, monkeypatch):
    ws, _ = dirs
    (ws / "big.bin").write_bytes(b"x" * 2048)
    monkeypatch.setattr(wt, "MAX_TRANSFER_BYTES", 1024)
    r = _run(direction="to_vault", workspace_path="big.bin", vault_path="big.bin")
    assert not r["ok"] and "limit" in r["error"]


def test_to_vault_respects_shared_folder_role(dirs, tmp_path):
    from platform_core import shared_mounts

    ws, _ = dirs
    sh = tmp_path / "shared-ops"
    sh.mkdir()
    (ws / "o.csv").write_text("a,b\n1,2\n")
    try:
        shared_mounts.set_mounts({"Ops": {"path": str(sh), "role": "reader"}})
        r = _run(direction="to_vault", workspace_path="o.csv", vault_path="Shared/Ops/o.csv")
        assert not r["ok"] and "read-only" in r["error"] and not (sh / "o.csv").exists()
        shared_mounts.set_mounts({"Ops": {"path": str(sh), "role": "editor"}})
        r = _run(direction="to_vault", workspace_path="o.csv", vault_path="Shared/Ops/o.csv")
        assert r["ok"] and (sh / "o.csv").read_text() == "a,b\n1,2\n"
    finally:
        shared_mounts.set_mounts({})
