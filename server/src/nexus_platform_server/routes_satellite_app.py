# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Satellite app (Tauri): minimum version, device identity and download.

Endpoints deliberadamente pequenos e SEM segredo:

- ``GET /relay/version`` (public) — ``min_app_version``,
  ``supported_protocol_versions`` and the latest published version. This is what the
  satellite's auto-update queries (bridge §3).
- ``GET /relay/whoami`` (Bearer device token) — returns ``device_id`` and name.
  The app uses it in manual pairing (server + code) to validate the token and
  discover its ``device_id`` without consuming the pairing window; 401 when
  the device was revoked ⇒ the app goes back to the "unpaired" state.
- ``GET /api/satellite/download`` (public) — lists the installers present in
  ``<data_dir>/satellite-dist/`` (empty ⇒ ``available=false``; the card shows
  "coming soon" instead of a broken link).
- ``GET /download/satellite/{filename}`` — serves one of those files.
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

# Mirrors relay.PROTOCOL_VERSION (not imported: relay imports this module).
PROTOCOL_VERSION = 1

# Minimum accepted version of the satellite app (env override, e.g. after a major).
MIN_APP_VERSION = "0.1.0"
_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_EXTS = (".dmg", ".app.tar.gz", ".zip", ".msi", ".exe", ".AppImage", ".deb", ".tar.gz", ".sh")


def min_app_version() -> str:
    return os.environ.get("NEXUS_PLATFORM_SATELLITE_MIN_VERSION", "").strip() or MIN_APP_VERSION


def version_tuple(value: str) -> tuple[int, ...]:
    """'0.1.2-beta' -> (0, 1, 2). Non-numeric parts become 0."""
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
    """install.sh from the checkout itself: the `curl | sudo sh` one-liner works
    without depending on a manual copy to satellite-dist/ (which still applies
    to binaries). Only exists in a deploy from the repo (production/checkout)."""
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
    # Language of the device owner's account (pt|en|es; null = follow the system).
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
    # available = there are installable BINARIES (download card); the repo's
    # install.sh is always in the list (server pairing one-liner), but
    # alone it does not turn the card on.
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
        target = _repo_install_sh(request) or target  # install.sh may come from the repo
    if not target.is_file() or target.name not in {p.name for p in _files(request)}:
        raise ApiProblem(404, "file not found", code="file_not_found")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return FileResponse(target, filename=filename, headers={"X-Content-SHA256": digest})
