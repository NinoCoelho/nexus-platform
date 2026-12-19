# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Validação do branding corporativo (global_settings ``branding``)."""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from .errors import ApiProblem

COLOR_KEYS = ("primary", "accent", "background", "surface", "text")
MAX_LOGO_BYTES = 300 * 1024
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_DATA_URI = re.compile(r"^data:(image/(?:png|svg\+xml|webp));base64,([A-Za-z0-9+/=\s]+)$")
_SVG_BAD = re.compile(
    rb"<\s*script|<\s*foreignObject|<\s*iframe|<\s*embed|<\s*object|\bon[a-z]+\s*="
    rb"|javascript\s*:|data\s*:\s*text/html|<!ENTITY",
    re.I,
)
_FONT_FAMILY = re.compile(r"^[\w .,'\"-]{1,100}$")


def _bad(msg: str) -> ApiProblem:
    return ApiProblem(422, msg, code="invalid_branding")


def _logo(raw: Any) -> str | None:
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise _bad("logo must be a data URI or null")
    m = _DATA_URI.match(raw.strip())
    if not m:
        raise _bad("logo must be a png, svg or webp base64 data URI")
    try:
        data = base64.b64decode(re.sub(r"\s", "", m.group(2)), validate=True)
    except ValueError:
        raise _bad("logo is not valid base64") from None
    if len(data) > MAX_LOGO_BYTES:
        raise _bad("logo too large (max 300KB)")
    if m.group(1) == "image/svg+xml" and _SVG_BAD.search(data):
        raise _bad("svg logo contains active content")
    return raw.strip()


def validate_branding(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _bad("body must be an object")
    name = body.get("name", "")
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise _bad("name must be a string up to 80 chars")
    colors_in = body.get("colors")
    if not isinstance(colors_in, dict):
        raise _bad("colors required")
    colors: dict[str, str] = {}
    for key in COLOR_KEYS:
        v = colors_in.get(key)
        if not isinstance(v, str) or not _HEX.match(v):
            raise _bad(f"colors.{key} must be #rrggbb")
        colors[key] = v.lower()
    font_in = body.get("font") if isinstance(body.get("font"), dict) else {}
    family = font_in.get("family", "")
    if not isinstance(family, str) or (family and not _FONT_FAMILY.match(family)):
        raise _bad("invalid font.family")
    url = font_in.get("url")
    if url in (None, ""):
        url = None
    else:
        parsed = urlparse(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.netloc or any(c in url for c in "\"'<>() \\"):
            raise _bad("font.url must be an https URL")
    return {
        "name": name.strip(),
        "logo": _logo(body.get("logo")),
        "colors": colors,
        "font": {"family": family, "url": url},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
