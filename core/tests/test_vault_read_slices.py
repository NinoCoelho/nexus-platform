# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""vault.read_file offset/limit are BYTES, snapped to UTF-8 boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest

import platform_core.vault as vault


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    return tmp_path


def _page(rel: str, limit: int) -> str:
    out, offset = [], 0
    for _ in range(10_000):
        r = vault.read_file(rel, offset=offset, limit=limit)
        out.append(r["content"])
        nxt = (r.get("slice") or {}).get("next_offset")
        if nxt is None:
            break
        assert nxt > offset
        offset = nxt
    return "".join(out)


@pytest.mark.parametrize("limit", [1, 2, 3, 7, 50])
def test_paging_accents_roundtrips(root: Path, limit: int) -> None:
    text = "ação coração — exportações São Paulo ñ 日本\n" * 20
    (root / "a.md").write_text(text, encoding="utf-8")
    assert _page("a.md", limit) == text


def test_bytes_returned_is_bytes(root: Path) -> None:
    (root / "b.md").write_text("ééééé", encoding="utf-8")  # 10 bytes
    r = vault.read_file("b.md", offset=0, limit=4)
    assert r["content"] == "éé"
    assert r["slice"]["bytes_returned"] == 4
    assert r["slice"]["next_offset"] == 4


def test_offset_inside_multibyte_char(root: Path) -> None:
    (root / "c.md").write_text("aéb", encoding="utf-8")
    r = vault.read_file("c.md", offset=2, limit=10)  # mid-é → snaps back
    assert r["content"] == "éb"


def test_ascii_unchanged(root: Path) -> None:
    (root / "d.md").write_text("abcdef", encoding="utf-8")
    r = vault.read_file("d.md", offset=2, limit=2)
    assert r["content"] == "cd" and r["slice"]["next_offset"] == 4
