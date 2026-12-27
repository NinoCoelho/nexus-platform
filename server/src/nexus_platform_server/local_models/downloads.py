# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Resumable, verified download of one catalog model, in a thread."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from ..model_fetch import FetchError, ModelFetcher
from .catalog import CatalogFile, CatalogModel

_log = logging.getLogger(__name__)
_CHUNK = 1 << 20
_MAX_REDIRECTS = 5
_ATTEMPTS = 5
_SPARE_BYTES = 5 * 10**9  # what must still be free on the disk afterwards
_DONE = ".nexus-verified.json"


class Cancelled(Exception):
    pass


def _stamp(model: CatalogModel) -> dict[str, str]:
    return {f.name: f.pin.sha256 for f in model.files}


def installed(model: CatalogModel, folder: Path) -> bool:
    """Verified by a finished download, and every file still there with its size. The hashes were
    checked then: re-reading tens of GB on every listing is not an option."""
    try:
        if json.loads((folder / _DONE).read_text()) != _stamp(model):
            return False
        return all((folder / f.name).stat().st_size == f.pin.size for f in model.files)
    except (OSError, ValueError):
        return False


def on_disk(model: CatalogModel, folder: Path) -> int:
    total = 0
    for f in model.files:
        for path in (folder / f.name, folder / f"{f.name}.part"):
            if path.is_file():
                total += min(path.stat().st_size, f.pin.size)
                break
    return total


class Download:
    """state: downloading | done | cancelled | error (with ``code``)."""

    def __init__(
        self,
        model: CatalogModel,
        folder: Path,
        on_done: Callable[[CatalogModel], None],
        *,
        transport: httpx.BaseTransport | None = None,
        backoff: float = 2.0,
    ) -> None:
        self.model = model
        self.folder = folder
        self.state = "downloading"
        self.code: str | None = None
        self.done = on_disk(model, folder)
        self._on_done = on_done
        self._transport = transport
        self._backoff = backoff
        self._cancel = threading.Event()
        self._policy = ModelFetcher(folder)  # only its host allowlist is used
        self._thread = threading.Thread(target=self._run, name=f"model-{model.id}", daemon=True)

    def start(self) -> Download:
        self._thread.start()
        return self

    def cancel(self) -> None:
        """Keeps what was downloaded: the next attempt continues from there."""
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def _run(self) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            missing = self.model.size - on_disk(self.model, self.folder)
            if shutil.disk_usage(self.folder).free < missing + _SPARE_BYTES:
                self.state, self.code = "error", "no_space"
                return
            for f in self.model.files:
                self._file(f)
            (self.folder / _DONE).write_text(json.dumps(_stamp(self.model)))
            self._on_done(self.model)
            self.state = "done"
        except Cancelled:
            self.state = "cancelled"
        except FetchError as exc:
            _log.warning("local model %s: %s", self.model.id, exc)
            self.state, self.code = "error", "download_failed"
        except Exception:  # noqa: BLE001 — shown in the UI; never takes the gateway down
            _log.exception("local model %s: download failed", self.model.id)
            self.state, self.code = "error", "download_failed"

    def _file(self, f: CatalogFile) -> None:
        dest, part = self.folder / f.name, self.folder / f"{f.name}.part"
        if dest.is_file():
            if dest.stat().st_size == f.pin.size and self._hash(dest).hexdigest() == f.pin.sha256:
                return
            dest.unlink()
        failures = 0
        while True:
            before = part.stat().st_size if part.exists() else 0
            try:
                digest = self._fetch(f, part)
                break
            except (httpx.HTTPError, FetchError) as exc:
                if isinstance(exc, FetchError) and not getattr(exc, "transient", False):
                    raise
                # progress resets the count: a long download may drop many times
                failures = 1 if part.exists() and part.stat().st_size > before else failures + 1
                if failures >= _ATTEMPTS:
                    raise FetchError(f"{f.name}: {type(exc).__name__}") from exc
                if self._cancel.wait(self._backoff * 2 ** (failures - 1)):
                    raise Cancelled from None
        if digest != f.pin.sha256:
            part.unlink(missing_ok=True)
            raise FetchError(f"{f.name}: SHA-256 mismatch (file discarded)")
        os.replace(part, dest)

    def _hash(self, path: Path):  # noqa: ANN202 — hashlib's type is private
        """Of what is already here (not progress: those bytes are already counted)."""
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while chunk := fh.read(_CHUNK):
                if self._cancel.is_set():
                    raise Cancelled
                h.update(chunk)
        return h

    def _fetch(self, f: CatalogFile, part: Path) -> str:
        if part.exists() and part.stat().st_size > f.pin.size:
            part.unlink()
        h = self._hash(part) if part.exists() else hashlib.sha256()
        have = part.stat().st_size if part.exists() else 0
        if have == f.pin.size:
            return h.hexdigest()
        others = on_disk(self.model, self.folder) - have
        url = f.url
        with httpx.Client(timeout=30, follow_redirects=False, transport=self._transport, trust_env=False) as client:
            for _ in range(_MAX_REDIRECTS + 1):
                if not self._policy._host_allowed(url):
                    raise FetchError(f"host not allowed: {urlparse(url).hostname}")
                headers = {"Accept-Encoding": "identity"} | ({"Range": f"bytes={have}-"} if have else {})
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        url = urljoin(url, resp.headers.get("location", ""))
                        continue
                    if resp.status_code not in (200, 206):
                        exc = FetchError(f"HTTP {resp.status_code} on {f.name}")
                        exc.transient = resp.status_code >= 500 or resp.status_code == 429  # type: ignore[attr-defined]
                        raise exc
                    if have and resp.status_code == 200:  # the server ignored the range
                        h, have = hashlib.sha256(), 0
                    with part.open("ab" if have else "wb") as fh:
                        for chunk in resp.iter_bytes(_CHUNK):
                            if self._cancel.is_set():
                                raise Cancelled
                            have += len(chunk)
                            if have > f.pin.size:
                                raise FetchError(f"{f.name}: larger than the pinned size")
                            h.update(chunk)
                            fh.write(chunk)
                            self.done = others + have
                    if have != f.pin.size:
                        raise httpx.ReadError("connection closed early")
                    return h.hexdigest()
        raise FetchError("too many redirects")
