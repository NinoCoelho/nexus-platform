# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The curated list (``catalog.json``, written by ``satellite/scripts/local_models_catalog.py``).

Every file is pinned: repository, revision, SHA-256 and size.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..model_fetch import Pin

# Families whose tool calls were tested with the agent (`model_type` in config.json).
SUPPORTED_TYPES = ("qwen3_5", "qwen3_5_moe", "qwen4_moe", "lfm2_moe", "gemma4")
# Not in the released mlx-lm yet: served with the pinned copy in ``mlx-next``.
NEXT_TYPES = ("qwen4_moe",)


@dataclass(frozen=True)
class CatalogFile:
    name: str
    repo: str
    revision: str
    path: str
    pin: Pin

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{self.path}"


@dataclass(frozen=True)
class CatalogModel:
    id: str
    label: str
    repo: str
    license: str
    license_url: str
    params_b: float
    active_params_b: float
    context: int
    min_ram_gb: int
    engine: str = "mlx"
    experimental: bool = False
    license_note: str = ""
    files: tuple[CatalogFile, ...] = field(default=(), repr=False)

    @property
    def size(self) -> int:
        return sum(f.pin.size for f in self.files)


def _model(raw: dict[str, Any]) -> CatalogModel:
    files = tuple(
        CatalogFile(f["name"], f["repo"], f["revision"], f.get("path", f["name"]), Pin(f["sha256"], f["size"]))
        for f in raw["files"]
    )
    return CatalogModel(**{**raw, "files": files})


@lru_cache(maxsize=1)
def load() -> tuple[CatalogModel, ...]:
    raw = json.loads((Path(__file__).parent / "catalog.json").read_text())
    return tuple(_model(m) for m in raw["models"])


def recommended(models: tuple[CatalogModel, ...], ram_gb: float) -> str | None:
    """The largest tested model that fits this Mac, without licence limits to explain."""
    fits = [m for m in models if not m.experimental and not m.license_note and m.min_ram_gb <= ram_gb]
    return max(fits, key=lambda m: (m.min_ram_gb, m.params_b)).id if fits else None
