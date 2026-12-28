# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Refining a draft in place: the previous text is kept once as ``<draft>.md.bak`` so the change can be undone."""

from __future__ import annotations

import re

from .. import vault

_FRONT = re.compile(r"\A---\n.*?\n---\n+", re.S)


async def refine(engine, rel: str, instruction: str) -> None:
    text = vault.read_file(rel)["content"]
    m = _FRONT.match(text)
    front = m[0] if m else ""
    new = await engine.refine(text[len(front) :].strip(), instruction)
    vault.write_file_bytes(f"{rel}.bak", text.encode("utf-8"))
    vault.write_file(rel, f"{front}{new}\n")


def undo(rel: str) -> None:
    """One level: restores the previous version and drops it."""
    previous = vault.resolve_path(f"{rel}.bak")
    vault.write_file(rel, previous.read_text(encoding="utf-8"))
    previous.unlink()
