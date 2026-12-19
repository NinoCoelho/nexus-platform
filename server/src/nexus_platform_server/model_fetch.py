# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Download automático (e verificado) do modelo spawn-router.

Só um GET de arquivos públicos de uma REVISÃO FIXADA da Hugging Face; nenhum
dado do usuário vai no request. Os arquivos baixados são dados NÃO CONFIÁVEIS:
cada um tem SHA-256 e tamanho fixados aqui; divergiu = descartado. Nunca se
baixa `model.pt` (pickle) nem o fp32 — só a lista `PINNED_FILES`.

- Escrita atômica (`.part` -> rename), teto de tamanho = tamanho fixado,
  timeout, retry com backoff, redirecionamento só para hosts permitidos
  (huggingface.co/hf.co e CDN; com espelho, apenas o host do espelho).
- Estado `idle|downloading|ready|error` + motivo, em `ModelFetcher.status()`.
- Pré-carga de build/deploy: `python -m nexus_platform_server.model_fetch`
  (exit 0 = modelo verificado em disco, 1 = falhou).

Para atualizar a revisão: troque `REVISION` e os hashes/tamanhos de
`PINNED_FILES` (ver docs/naie-classifier.md)."""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

_log = logging.getLogger(__name__)

REPO = "afterbuild/spawn-router"
REVISION = "b9c1500ba44fef0218d01f56a5c23c6b0c04c7d2"
DEFAULT_BASE = f"https://huggingface.co/{REPO}/resolve/{REVISION}"
MODEL_FILE = "spawn_router.int8.onnx"
SPM_FILE = "spm.model"
CONFIG_FILE = "model_config.json"
TEMPERATURE_FILE = "temperature_scaling.json"


@dataclass(frozen=True)
class Pin:
    sha256: str
    size: int


PINNED_FILES: dict[str, Pin] = {
    MODEL_FILE: Pin("3a470be499ac8d498cc203c4f7b885dba84a46ea0e93ec7b34f590d6cbdc5086", 171774530),
    SPM_FILE: Pin("c679fbf93643d19aab7ee10c0b99e460bdbc02fedf34b92b05af343b4af586fd", 2464616),
    CONFIG_FILE: Pin("beb88841ad01febb1e5aec5ca5a73adeed09ac324189cbdb63124ae506e7ac1b", 996),
    TEMPERATURE_FILE: Pin("5910c215cbbf4910691745436cc45b82fbeb6b998c63696f462e0a813a8d06e3", 183),
    "LICENSE": Pin("94308ec2b1d64780e452b4f202a43f4b0a5ca5d4f3dc4094b42fced34c480ca0", 1067),
    "NOTICE": Pin("1cc62eaf097794345d7c1792235ced14a09e091851f9c167c8df34f9fc4ea7ac", 1314),
    "onnx_metadata.json": Pin(
        "e9075e202af27e206c74b3b6518d303ace329ef73f31407481c76933f11cc3ac", 1264
    ),
}

_HF_HOSTS = ("huggingface.co", "hf.co")  # + subdomínios (CDN: cdn-lfs.*, cas-bridge.xethub.*)
_MAX_REDIRECTS = 5
_CHUNK = 1 << 20


class FetchError(Exception):
    """Falha definitiva ou transitória do download (mensagem sem segredos)."""


def default_models_dir() -> Path:
    home = Path(os.environ.get("NEXUS_PLATFORM_HOME", "~/.nexus-platform")).expanduser()
    return home / "models" / "spawn-router"


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def file_ok(path: Path, pin: Pin) -> bool:
    """Arquivo presente, com o tamanho e o SHA-256 fixados."""
    try:
        return path.is_file() and path.stat().st_size == pin.size and _sha256_of(path) == pin.sha256
    except OSError:
        return False


class ModelFetcher:
    """Baixa/verifica `PINNED_FILES` em `models_dir`. Thread-safe."""

    def __init__(
        self,
        models_dir: str | Path,
        base: str = "",
        *,
        pins: dict[str, Pin] | None = None,
        attempts: int = 3,
        backoff: float = 2.0,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.dir = Path(models_dir)
        self.base = (base or DEFAULT_BASE).rstrip("/")
        self.mirror = bool(base)
        self.pins = dict(pins if pins is not None else PINNED_FILES)
        self.attempts = max(1, attempts)
        self.backoff = backoff
        self.timeout = timeout
        self._transport = transport
        self._lock = threading.Lock()
        self._state = "idle"
        self._reason: str | None = None
        self._thread: threading.Thread | None = None

    # -- estado -----------------------------------------------------------------

    def _set(self, state: str, reason: str | None = None) -> None:
        with self._lock:
            self._state, self._reason = state, reason

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def ready(self) -> bool:
        return self.state == "ready"

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"state": self._state, "reason": self._reason, "dir": str(self.dir)}

    # -- política de rede ---------------------------------------------------------

    def _host_allowed(self, url: str) -> bool:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        if self.mirror:
            return host == (urlparse(self.base).hostname or "").lower() and u.scheme in (
                "http",
                "https",
            )
        if u.scheme != "https":
            return False
        return any(host == h or host.endswith("." + h) for h in _HF_HOSTS)

    def _download(self, name: str, pin: Pin) -> None:
        """Um GET (com redirecionamentos validados à mão) -> .part -> rename."""
        self.dir.mkdir(parents=True, exist_ok=True)
        dest = self.dir / name
        part = self.dir / (name + ".part")
        url = f"{self.base}/{name}"
        if not self._host_allowed(url):
            raise FetchError(f"origem não permitida: {urlparse(url).hostname}")
        try:
            with httpx.Client(
                timeout=httpx.Timeout(self.timeout),
                follow_redirects=False,
                transport=self._transport,
                trust_env=False,
            ) as client:
                for _ in range(_MAX_REDIRECTS + 1):
                    with client.stream("GET", url) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            loc = resp.headers.get("location", "")
                            url = urljoin(url, loc)
                            if not loc or not self._host_allowed(url):
                                raise FetchError(
                                    f"redirecionamento recusado para {urlparse(url).hostname}"
                                )
                            continue
                        if resp.status_code != 200:
                            raise FetchError(f"HTTP {resp.status_code} em {name}")
                        declared = resp.headers.get("content-length")
                        if declared and declared.isdigit() and int(declared) > pin.size:
                            raise FetchError(f"{name}: tamanho excede o fixado ({declared})")
                        h = hashlib.sha256()
                        total = 0
                        with part.open("wb") as fh:
                            for chunk in resp.iter_bytes(_CHUNK):
                                total += len(chunk)
                                if total > pin.size:
                                    raise FetchError(f"{name}: tamanho excede o fixado")
                                h.update(chunk)
                                fh.write(chunk)
                        if total != pin.size:
                            raise FetchError(f"{name}: tamanho {total} != {pin.size}")
                        if h.hexdigest() != pin.sha256:
                            raise FetchError(f"{name}: SHA-256 divergente (arquivo descartado)")
                        os.replace(part, dest)
                        return
                raise FetchError("redirecionamentos demais")
        except httpx.HTTPError as exc:
            raise FetchError(f"{name}: {type(exc).__name__}") from exc
        finally:
            part.unlink(missing_ok=True)

    # -- API ----------------------------------------------------------------------

    def ensure(self, *, download: bool = True) -> bool:
        """Verifica (e, se `download`, baixa) todos os arquivos. Síncrono; nunca
        levanta. Devolve True com o estado `ready`."""
        self._set("downloading")
        try:
            for name, pin in self.pins.items():
                path = self.dir / name
                if file_ok(path, pin):
                    continue
                if path.exists():
                    _log.warning("model file %s diverges from the pin, replacing", name)
                    if not download:
                        raise FetchError(f"{name}: hash divergente")
                    path.unlink(missing_ok=True)
                if not download:
                    raise FetchError(f"{name}: ausente (auto_download desligado)")
                last: FetchError | None = None
                for attempt in range(self.attempts):
                    try:
                        self._download(name, pin)
                        last = None
                        break
                    except FetchError as exc:
                        last = exc
                        if "recusad" in str(exc) or "não permitida" in str(exc):
                            break  # política: repetir não ajuda
                        if attempt + 1 < self.attempts:
                            time.sleep(self.backoff * (2**attempt))
                if last is not None:
                    raise last
            self._set("ready")
            return True
        except FetchError as exc:
            self._set("error", str(exc)[:300])
        except Exception as exc:  # noqa: BLE001 — nunca derruba o gateway
            self._set("error", f"{type(exc).__name__}: {exc}"[:300])
        _log.warning("spawn-router model not available: %s", self.status()["reason"])
        return False

    def start(self, *, download: bool = True) -> None:
        """Dispara `ensure` numa thread daemon (idempotente)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._state = "downloading"
            self._thread = threading.Thread(
                target=self.ensure,
                kwargs={"download": download},
                name="spawn-router-fetch",
                daemon=True,
            )
            self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)


_FETCHERS: dict[tuple[str, str], ModelFetcher] = {}
_FETCHERS_LOCK = threading.Lock()


def get_fetcher(models_dir: str | Path, base: str = "") -> ModelFetcher:
    """Um fetcher por (dir, espelho): o runtime e o gateway compartilham o estado."""
    key = (str(models_dir), base)
    with _FETCHERS_LOCK:
        f = _FETCHERS.get(key)
        if f is None:
            f = _FETCHERS[key] = ModelFetcher(models_dir, base)
        return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Baixa/verifica o modelo spawn-router (revisão e SHA-256 fixados)."
    )
    ap.add_argument("--dir", type=Path, default=None, help="destino (padrão: <home>/models/spawn-router)")
    ap.add_argument("--base", default="", help="espelho opcional (padrão: huggingface.co, revisão fixada)")
    args = ap.parse_args(argv)
    f = ModelFetcher(args.dir or default_models_dir(), args.base)
    if f.ensure():
        print(f"OK: spawn-router verificado em {f.dir} (revisão {REVISION[:8]})")
        return 0
    print(f"ERRO: {f.status()['reason']}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
