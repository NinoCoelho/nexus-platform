# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""What the app does with local models: list, download, link, use, remove, serve."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import platform as host
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from ..model_caps import load_quality
from . import catalog
from .catalog import CatalogModel
from .downloads import Download, installed, on_disk
from .runtime import Runtime, RuntimeFailed

_log = logging.getLogger(__name__)
PROVIDER_ID = "local-mlx"
PROVIDER_NAME = "Neste Mac"
MIN_MACOS = 15
_LINKED = "linked.json"
_LINKABLE = {".json", ".safetensors", ".jinja", ".txt", ".model"}


class LocalModelError(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def is_managed(provider_id: Any) -> bool:
    """The provider whose address and key only the gateway knows (they change at every start)."""
    return provider_id == PROVIDER_ID


def _ram_gb() -> float:
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1024**3


def _macos_major() -> int:
    try:
        return int(host.mac_ver()[0].split(".")[0])
    except ValueError:
        return 0


class LocalModels:
    def __init__(
        self,
        data_dir: Path,
        store: Any,
        *,
        models: tuple[CatalogModel, ...] | None = None,
        runtime: Runtime | None = None,
        engine_dir: Path | None = None,
        ram_gb: float | None = None,
        transport: Any = None,
    ) -> None:
        self.root = data_dir / "models" / "mlx"
        self._store = store
        self._models = models if models is not None else catalog.load()
        self._runtime = runtime or Runtime(data_dir / "logs" / "local-model.log")
        # next to server/ in the app bundle (satellite/scripts/build_runtime.sh)
        self._engines = engine_dir or Path(
            os.environ.get("NEXUS_PLATFORM_MLX_DIR") or Path(__file__).resolve().parents[4] / "mlx"
        )
        self._ram_gb = ram_gb if ram_gb is not None else _ram_gb()
        self._transport = transport
        self._downloads: dict[str, Download] = {}
        self._lock = threading.RLock()

    # -- state --------------------------------------------------------------------

    def unavailable(self) -> str | None:
        if not (self._engines / "site").is_dir():
            return "engine_missing"
        return "macos_too_old" if _macos_major() < MIN_MACOS else None

    def _known(self) -> dict[str, CatalogModel]:
        return {m.id: m for m in (*self._models, *self._linked())}

    def _linked(self) -> list[CatalogModel]:
        try:
            raw = json.loads((self.root / _LINKED).read_text())
        except (OSError, ValueError):
            return []
        return [CatalogModel(**m) for m in raw]

    def _save_linked(self, models: list[CatalogModel]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        raw = [{k: v for k, v in dataclasses.asdict(m).items() if k != "files"} for m in models]
        temp = self.root / f"{_LINKED}.tmp"
        temp.write_text(json.dumps(raw))
        temp.replace(self.root / _LINKED)

    def _get(self, model_id: str) -> CatalogModel:
        model = self._known().get(model_id)
        if model is None:
            raise LocalModelError("model_not_found", "unknown local model", 404)
        return model

    def _ready(self, model: CatalogModel) -> bool:
        folder = self.root / model.id
        if model.files:
            return installed(model, folder)
        # linked: the files belong to someone else and may be gone
        weights = list(folder.glob("*.safetensors"))
        return bool(weights) and all(w.exists() for w in weights) and (folder / "tokenizer.json").exists()

    def _row(self, model_id: str) -> dict[str, Any] | None:
        return next(
            (
                r
                for r in self._store.list_models()
                if is_managed(r.get("provider_id")) and r["upstream_model"] == model_id
            ),
            None,
        )

    def view(self) -> dict[str, Any]:
        serving = self._runtime.serving
        best = catalog.recommended(self._models, self._ram_gb)
        items = []
        for m in self._known().values():
            row, download = self._row(m.id), self._downloads.get(m.id)
            ready = self._ready(m)
            state = "ready" if ready else (download.state if download and download.state != "done" else "absent")
            items.append(
                {
                    "id": m.id, "label": m.label, "repo": m.repo, "size": m.size,
                    "license": m.license, "license_url": m.license_url, "license_note": m.license_note,
                    "params_b": m.params_b, "active_params_b": m.active_params_b, "context": m.context,
                    "min_ram_gb": m.min_ram_gb, "fits": m.min_ram_gb <= self._ram_gb,
                    "experimental": m.experimental, "recommended": m.id == best, "linked": not m.files,
                    "state": state, "error": download.code if download and state == "error" else None,
                    "downloaded": m.size if ready else (
                        download.done if download and state == "downloading" else on_disk(m, self.root / m.id)
                    ),
                    "in_use": bool(row and row["is_default"]), "name": row["name"] if row else None,
                    "loaded": serving == self.root / m.id,
                }
            )
        return {"unavailable": self.unavailable(), "ram_gb": round(self._ram_gb), "models": items}

    # -- actions ------------------------------------------------------------------

    def _check(self, model: CatalogModel) -> None:
        reason = self.unavailable()
        if reason:
            raise LocalModelError(reason, "local models need macOS 15 or newer and the app's MLX engine")
        if model.min_ram_gb > self._ram_gb:
            raise LocalModelError("not_enough_memory", f"this model needs {model.min_ram_gb} GB of memory")

    def download(self, model_id: str) -> None:
        with self._lock:
            model = self._get(model_id)
            self._check(model)
            if not model.files or self._ready(model):
                return
            if any(d.state == "downloading" for d in self._downloads.values()):
                raise LocalModelError("download_running", "another model is being downloaded")
            self._start_download(model)

    def _start_download(self, model: CatalogModel) -> None:
        folder = self.root / model.id
        self._downloads[model.id] = Download(model, folder, self._register, transport=self._transport).start()

    def cancel(self, model_id: str) -> None:
        download = self._downloads.get(model_id)
        if download:
            download.cancel()

    def _register(self, model: CatalogModel, *, default: bool | None = None) -> None:
        """The model as any other in the catalog; the first one of a new installation is the default."""
        with self._lock:
            if self._store.get_provider(PROVIDER_ID) is None:
                self._store.create_provider(PROVIDER_ID, PROVIDER_NAME, None, None, True, True)
            row = self._row(model.id)
            rows = self._store.list_models()
            if default is None:
                default = bool(row and row["is_default"]) or not any(r["is_default"] and r["enabled"] for r in rows)
            name = row["name"] if row else model.label
            if row is None and any(r["name"] == name for r in rows):
                name = f"{name} (Mac)"
            self._store.upsert_model(
                name=name, base_url="", api_key_env="", upstream_model=model.id,
                input_price=0.0, output_price=0.0, is_default=default, enabled=True,
                provider_id=PROVIDER_ID, context_window=model.context, vision=False,
                deployment="local",
                quality=load_quality(row["quality"]) if row else None,
                routing_enabled=bool(row["routing_enabled"]) if row else True,
                allow_fallback=False,  # a failure elsewhere must not load tens of GB unasked
            )

    def use(self, model_id: str) -> None:
        model = self._get(model_id)
        self._check(model)
        if not self._ready(model):
            raise LocalModelError("not_downloaded", "download the model first")
        self._register(model, default=True)

    async def remove(self, model_id: str) -> None:
        model = self._get(model_id)
        row = self._row(model_id)
        others = [r for r in self._store.list_models() if r["enabled"] and (row is None or r["name"] != row["name"])]
        if row and row["is_default"] and others:
            # picking the next default here could send conversations to the cloud unnoticed
            raise LocalModelError("default_active", "choose another default model first")
        folder = self.root / model.id
        download = self._downloads.pop(model_id, None)
        if download:
            download.cancel()
            await asyncio.to_thread(download.join, 10)
        if self._runtime.serving == folder:
            await self._runtime.stop()
        if row:
            self._store.delete_model(row["name"])
        if folder.is_dir():
            shutil.rmtree(folder)  # a linked model only has links here: its files stay
        if not model.files:
            self._save_linked([m for m in self._linked() if m.id != model_id])

    async def unload(self) -> None:
        await self._runtime.stop()

    # -- a model that is already on this Mac ----------------------------------------

    def link(self, path: str) -> str:
        source = Path(path).expanduser()
        try:
            source = source.resolve(strict=True)
            config = json.loads((source / "config.json").read_text())
            weights = [f for f in source.glob("*.safetensors") if f.is_file()]
        except (OSError, ValueError) as exc:
            raise LocalModelError("not_a_model", "no MLX model in this folder", 422) from exc
        kind = str(config.get("model_type") or "")
        if not weights or not isinstance(config.get("quantization"), dict):
            raise LocalModelError("not_a_model", "no quantized MLX model in this folder", 422)
        if kind not in catalog.SUPPORTED_TYPES:
            raise LocalModelError("unsupported_model", f"model type not supported: {kind}", 422)
        size_gb = sum(f.stat().st_size for f in weights) / 1024**3
        text = config.get("text_config") or config
        model = CatalogModel(
            id="linked-" + re.sub(r"[^a-z0-9]+", "-", source.name.lower()).strip("-"),
            label=source.name, repo=str(source), license="", license_url="", params_b=0, active_params_b=0,
            context=min(int(text.get("max_position_embeddings") or 32768), 65536 if self._ram_gb >= 48 else 32768),
            # weights + working memory within the ~75% of RAM that macOS lets the GPU use
            min_ram_gb=round((size_gb * 1.1 + 3.5) / 0.75),
            engine="mlx-next" if kind in catalog.NEXT_TYPES else "mlx",
            experimental=kind in catalog.NEXT_TYPES,
        )
        self._check(model)
        with self._lock:
            known = self._known().get(model.id)
            if known and known.repo != model.repo:
                raise LocalModelError("model_exists", "another linked model has this folder name")
            tokenizer = None
            if not (source / "tokenizer.json").exists():
                tokenizer = self._missing_tokenizer(kind, model)
            folder = self.root / model.id
            folder.mkdir(parents=True, exist_ok=True)
            supplied = {f.name for f in tokenizer.files} if tokenizer else set()
            for f in source.iterdir():
                link = folder / f.name
                if f.is_file() and f.suffix in _LINKABLE and f.name not in supplied and not link.is_symlink():
                    link.symlink_to(f)
            self._save_linked([*(m for m in self._linked() if m.id != model.id), model])
            if tokenizer:
                self._start_download(tokenizer)
            else:
                self._register(model)
        return model.id

    def _missing_tokenizer(self, kind: str, model: CatalogModel) -> CatalogModel:
        """Some conversions ship only a tokenizer that is Python code, which we never run. The
        curated entry of the same family has the plain one."""
        for m in self._models:
            files = tuple(f for f in m.files if f.repo != m.repo)
            if kind in catalog.NEXT_TYPES and m.engine == "mlx-next" and files:
                return dataclasses.replace(model, files=files)
        raise LocalModelError("no_tokenizer", "this model has no tokenizer.json", 422)

    # -- serving --------------------------------------------------------------------

    async def endpoint(self, model_id: str) -> tuple[str, str]:
        model = self._get(model_id)
        self._check(model)
        if not self._ready(model):
            raise LocalModelError("not_downloaded", "the files of this local model are not on this Mac")
        engines = [self._engines / "site"]
        if model.engine != "mlx":
            engines.insert(0, self._engines / "next")
        try:
            return await self._runtime.endpoint(self.root / model.id, engines)
        except RuntimeFailed as exc:
            raise LocalModelError("local_model_failed", str(exc), 503) from exc

    async def shutdown(self) -> None:
        for download in self._downloads.values():
            download.cancel()
        await self._runtime.stop()
