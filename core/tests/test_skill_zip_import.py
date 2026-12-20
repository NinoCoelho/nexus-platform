# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill zip import: size caps, validate-before-touch, atomic swap."""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi import HTTPException

from platform_core.server.routes import chat
from platform_core.skills.registry import SkillRegistry


class _Upload:
    def __init__(self, data: bytes) -> None:
        self._b = io.BytesIO(data)

    async def read(self, n: int = -1) -> bytes:
        return self._b.read(n)


class _Req:
    def __init__(self, data: bytes) -> None:
        self.headers = {"content-type": "multipart/form-data; boundary=x"}
        self._data = data

    async def form(self):
        return {"file": _Upload(self._data)}


def _zip(files: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, d in files.items():
            zf.writestr(n, d)
        if symlink:
            zi = zipfile.ZipInfo(symlink)
            zi.external_attr = (0o120777) << 16
            zf.writestr(zi, "/etc/passwd")
    return buf.getvalue()


@pytest.fixture
def reg(tmp_path):
    r = SkillRegistry(tmp_path / "skills")
    d = tmp_path / "skills" / "myskill"
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text("OLD")
    (d / "keep.txt").write_text("keep")
    return r


async def _imp(reg, data):
    return await chat.import_skills_archive(_Req(data), reg)


async def test_good_import_replaces_atomically(reg):
    out = await _imp(reg, _zip({"myskill/SKILL.md": b"NEW"}))
    assert out["imported"] == ["myskill"]
    d = reg._dir / "myskill"
    assert (d / "SKILL.md").read_text() == "NEW" and not (d / "keep.txt").exists()
    assert [p.name for p in reg._dir.iterdir() if p.name.startswith(".import-")] == []


async def test_traversal_keeps_old_skill(reg):
    out = await _imp(reg, _zip({"myskill/SKILL.md": b"NEW", "myskill/../../evil.txt": b"x"}))
    assert out["imported"] == [] and out["skipped"][0]["reason"] == "path traversal"
    assert (reg._dir / "myskill" / "SKILL.md").read_text() == "OLD"
    assert (reg._dir / "myskill" / "keep.txt").exists()


async def test_symlink_member_rejected_keeps_old(reg):
    out = await _imp(reg, _zip({"myskill/SKILL.md": b"NEW"}, symlink="myskill/link"))
    assert out["imported"] == [] and "symlink" in out["skipped"][0]["reason"]
    assert (reg._dir / "myskill" / "SKILL.md").read_text() == "OLD"


async def test_zip_bomb_rejected(reg, monkeypatch):
    monkeypatch.setattr(chat, "_SKILL_ZIP_MAX_UNCOMPRESSED", 1000)
    with pytest.raises(HTTPException) as e:
        await _imp(reg, _zip({"myskill/SKILL.md": b"A" * 5000}))
    assert e.value.status_code == 413
    assert (reg._dir / "myskill" / "SKILL.md").read_text() == "OLD"


async def test_too_many_members_rejected(reg, monkeypatch):
    monkeypatch.setattr(chat, "_SKILL_ZIP_MAX_MEMBERS", 3)
    with pytest.raises(HTTPException) as e:
        await _imp(reg, _zip({f"myskill/f{i}": b"x" for i in range(10)}))
    assert e.value.status_code == 413


async def test_upload_size_capped(reg, monkeypatch):
    monkeypatch.setattr(chat, "_SKILL_ZIP_MAX_UPLOAD", 100)
    with pytest.raises(HTTPException) as e:
        await _imp(reg, b"\0" * 5000)
    assert e.value.status_code == 413


async def test_failed_extract_keeps_old(reg, monkeypatch):
    real = chat.os.replace
    calls = {"n": 0}

    def boom(a, b):
        calls["n"] += 1
        if calls["n"] == 2:  # the staging -> dest swap
            raise OSError("disk full")
        return real(a, b)

    monkeypatch.setattr(chat.os, "replace", boom)
    out = await _imp(reg, _zip({"myskill/SKILL.md": b"NEW"}))
    assert out["imported"] == [] and "extract failed" in out["skipped"][0]["reason"]
    assert (reg._dir / "myskill" / "SKILL.md").read_text() == "OLD"
    assert (reg._dir / "myskill" / "keep.txt").exists()
