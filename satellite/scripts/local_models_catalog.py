#!/usr/bin/env python3
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.
"""Writes local_models/catalog.json: pins every file of the curated models (public metadata only).

Run by hand when the list changes. Keeps the revisions already pinned unless ``--refresh``.
Only list a model after testing it with the agent and its tools.
"""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

OUT = Path(__file__).parents[2] / "server/src/nexus_platform_server/local_models/catalog.json"
APACHE = ("Apache-2.0", "https://www.apache.org/licenses/LICENSE-2.0")
KEEP = {".json", ".safetensors", ".jinja"}
SKIP = {"optiq_metadata.json", "optiq_vision.safetensors", "oq_imatrix_report.json", "configuration.json",
        "processor_config.json", "preprocessor_config.json", "video_preprocessor_config.json"}  # fmt: skip

# params/active in billions; context = what the app offers, not the model's maximum
MODELS = [
    dict(id="lfm2.5-8b-a1b", label="LFM2.5 8B-A1B", repo="LiquidAI/LFM2.5-8B-A1B-MLX-4bit",
         params_b=8, active_params_b=1, context=32768, min_ram_gb=16,
         license="LFM Open License v1.0", license_url="https://huggingface.co/LiquidAI/LFM2.5-8B-A1B-MLX-4bit/blob/main/LICENSE",
         license_note="commercial_limit"),
    dict(id="qwen3.5-4b", label="Qwen3.5 4B", repo="mlx-community/Qwen3.5-4B-OptiQ-4bit",
         params_b=4, active_params_b=4, context=32768, min_ram_gb=16),
    dict(id="qwen3.5-9b", label="Qwen3.5 9B", repo="mlx-community/Qwen3.5-9B-OptiQ-4bit",
         params_b=9, active_params_b=9, context=32768, min_ram_gb=24),
    dict(id="gemma-4-26b-a4b", label="Gemma 4 26B-A4B", repo="mlx-community/gemma-4-26b-a4b-it-4bit",
         params_b=26, active_params_b=4, context=65536, min_ram_gb=32),
    # To add after testing the official weights (only a variant was tested so far):
    # qwen3.6-35b-a3b, mlx-community/Qwen3.6-35B-A3B-4bit, 35B / 3B active, context 65536, 48 GB.
    dict(id="qwen4-35b-a3b", label="Qwen4 35B-A3B", repo="mlx-community/Qwen4-35B-A3B-oQ4e-mtp",
         params_b=35, active_params_b=3, context=65536, min_ram_gb=64, engine="mlx-next", experimental=True,
         compat=("Qwen/Qwen4-35B-A3B", "tokenizer-compat/")),
]  # fmt: skip


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 — fixed https host
        return resp.read()


def _files(repo: str, revision: str, prefix: str = "") -> list[dict]:
    info = json.loads(_get(f"https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true"))
    revision, out = info["sha"], []
    for s in info["siblings"]:
        path = s["rfilename"]
        name = path.removeprefix(prefix)
        if not path.startswith(prefix) or "/" in name or Path(name).suffix not in KEEP or name in SKIP:
            continue
        sha = (s.get("lfs") or {}).get("sha256")
        size = s["size"]
        if sha is None:  # small files have no published SHA-256
            body = _get(f"https://huggingface.co/{repo}/resolve/{revision}/{path}")
            sha, size = hashlib.sha256(body).hexdigest(), len(body)
        out.append({"name": name, "repo": repo, "revision": revision, "path": path, "sha256": sha, "size": size})
    return out


def main() -> None:
    pinned: dict[str, str] = {}
    if OUT.exists() and "--refresh" not in sys.argv:
        pinned = {f["repo"]: f["revision"] for m in json.loads(OUT.read_text())["models"] for f in m["files"]}
    models = []
    for m in MODELS:
        compat = m.pop("compat", None)
        files = {f["name"]: f for f in _files(m["repo"], pinned.get(m["repo"], "main"))}
        if compat:
            files |= {f["name"]: f for f in _files(compat[0], pinned.get(compat[0], "main"), compat[1])}
        for needed in ("config.json", "tokenizer.json", "tokenizer_config.json"):
            assert needed in files, (m["id"], needed)
        models.append({"license": APACHE[0], "license_url": APACHE[1], **m,
                       "files": sorted(files.values(), key=lambda f: f["size"])})  # fmt: skip
        print(m["id"], len(files), "files", round(sum(f["size"] for f in files.values()) / 1e9, 1), "GB")
    OUT.write_text(json.dumps({"models": models}, indent=1) + "\n")


if __name__ == "__main__":
    main()
