# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""App satélite (Tauri): versão mínima, identidade do device e download.

Endpoints deliberadamente pequenos e SEM segredo:

- ``GET /relay/version`` (público) — ``min_app_version``,
  ``supported_protocol_versions`` e a versão mais recente publicada. É o que o
  auto-update do satélite consulta (bridge §3).
- ``GET /relay/whoami`` (Bearer device token) — devolve ``device_id`` e nome.
  O app usa no pareamento manual (servidor + código) para validar o token e
  descobrir o seu ``device_id`` sem consumir a janela de pareamento; 401 quando
  o device foi revogado ⇒ o app volta ao estado "não pareado".
- ``GET /api/satellite/download`` (público) — lista os instaladores presentes em
  ``<data_dir>/satellite-dist/`` (vazio ⇒ ``available=false``; o card mostra
  "baixe em breve" em vez de um link quebrado).
- ``GET /download/satellite/{filename}`` — serve um desses arquivos.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from .errors import ApiProblem
from .security import PAIRED_CLIENT_KINDS, sha256_hex

router = APIRouter()

# Espelha relay.PROTOCOL_VERSION (não importado: relay importa este módulo).
PROTOCOL_VERSION = 1

# Versão mínima aceita do app satélite (override por env, ex.: após um major).
MIN_APP_VERSION = "0.1.0"
_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_EXTS = (".dmg", ".app.tar.gz", ".zip", ".msi", ".exe", ".AppImage", ".deb", ".tar.gz", ".sh")


def min_app_version() -> str:
    return os.environ.get("NEXUS_PLATFORM_SATELLITE_MIN_VERSION", "").strip() or MIN_APP_VERSION


def version_tuple(value: str) -> tuple[int, ...]:
    """'0.1.2-beta' -> (0, 1, 2). Partes não numéricas viram 0."""
    core = re.split(r"[-+]", str(value).strip().lstrip("v"), maxsplit=1)[0]
    out: list[int] = []
    for part in core.split("."):
        m = re.match(r"\d+", part)
        out.append(int(m.group(0)) if m else 0)
    return tuple(out) or (0,)


def app_version_too_old(app_version: str, minimum: str | None = None) -> bool:
    return version_tuple(app_version) < version_tuple(minimum or min_app_version())


def _dist_dir(request: Request) -> Path:
    return Path(request.app.state.platform.config.data_dir) / "satellite-dist"


def _repo_install_sh(request: Request) -> Path | None:
    """install.sh do próprio checkout: o one-liner `curl | sudo sh` funciona
    sem depender de cópia manual para satellite-dist/ (que continua valendo
    para binários). Só existe no deploy a partir do repo (produção/checkout)."""
    root = Path(__file__).resolve().parents[3]
    candidate = root / "satellite" / "scripts" / "install.sh"
    if candidate.is_file():
        return candidate
    return None


def _files(request: Request) -> list[Path]:
    d = _dist_dir(request)
    out: list[Path] = []
    if d.is_dir():
        out.extend(p for p in d.iterdir() if p.is_file() and p.name.endswith(_EXTS))
    repo_sh = _repo_install_sh(request)
    if repo_sh is not None and not any(p.name == "install.sh" for p in out):
        out.append(repo_sh)
    return sorted(out)


def _latest(files: list[Path]) -> str:
    best = (0,)
    for p in files:
        m = re.search(r"(\d+\.\d+\.\d+)", p.name)
        if m:
            best = max(best, version_tuple(m.group(1)))
    return ".".join(str(n) for n in best) if best != (0,) else ""


@router.get("/relay/version")
def relay_version(request: Request) -> dict[str, Any]:
    return {
        "min_app_version": min_app_version(),
        "latest_app_version": _latest(_files(request)),
        "supported_protocol_versions": [PROTOCOL_VERSION],
    }


@router.get("/relay/whoami")
def relay_whoami(request: Request) -> JSONResponse:
    token = ""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    platform = request.app.state.platform
    device = platform.store.get_active_device_by_token_hash(sha256_hex(token), exclude_kinds=PAIRED_CLIENT_KINDS) if token else None
    if device is None:
        return JSONResponse(
            {"error": {"code": "unauthorized", "message": "invalid or revoked device token"}},
            status_code=401,
        )
    # Idioma da conta do dono do dispositivo (pt|en|es; null = seguir o sistema).
    owner = platform.store.get_user(str(device.get("user_id") or "")) or {}
    language = owner.get("language") if owner.get("language") in ("pt", "en", "es") else None
    return JSONResponse(
        {
            "device_id": str(device["device_id"]),
            "name": str(device.get("name") or ""),
            "alias": str(device.get("alias") or ""),
            "kind": str(device.get("kind") or "satellite"),
            "language": language,
            "min_app_version": min_app_version(),
            "supported_protocol_versions": [PROTOCOL_VERSION],
        }
    )


@router.get("/api/satellite/download")
def satellite_download_list(request: Request) -> dict[str, Any]:
    files = _files(request)
    # available = há BINÁRIOS instaláveis (card de download); o install.sh do
    # repo entra na lista sempre (one-liner do pareamento de servidores), mas
    # sozinho não liga o card.
    return {
        "available": any(p.name != "install.sh" for p in files),
        "version": _latest(files),
        "min_app_version": min_app_version(),
        "files": [
            {
                "filename": p.name,
                "size": p.stat().st_size,
                "url": f"/download/satellite/{p.name}",
                "platform": (
                    "macos"
                    if p.name.endswith((".dmg", ".app.tar.gz"))
                    else "linux" if ("-linux-" in p.name or p.name == "install.sh") else "other"
                ),
            }
            for p in files
        ],
    }


@router.get("/download/satellite/{filename}")
def satellite_download(filename: str, request: Request) -> FileResponse:
    if not _FILENAME_RE.match(filename):
        raise ApiProblem(404, "file not found", code="file_not_found")
    target = _dist_dir(request) / filename
    if not target.is_file():
        target = _repo_install_sh(request) or target  # install.sh pode vir do repo
    if not target.is_file() or target.name not in {p.name for p in _files(request)}:
        raise ApiProblem(404, "file not found", code="file_not_found")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return FileResponse(target, filename=filename, headers={"X-Content-SHA256": digest})
