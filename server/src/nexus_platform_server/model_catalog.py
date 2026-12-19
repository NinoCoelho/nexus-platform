# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Public model catalog (OpenRouter) — value suggestions in the admin.

Serves `GET /admin/models/suggest`: given free text (e.g. "glm-5.4"), returns
public-catalog models with context, prices and capabilities so the master
can pre-fill the form. It is only a HINT — the operator checks and edits.

Network: a single GET to a fixed URL (`CATALOG_URL`), with no credential
headers and WITHOUT sending the typed text or anything about the user/system; the search
happens locally over the downloaded catalog. In-memory cache (TTL) + a copy on
disk (`<data_dir>/catalog/openrouter.json`, 0600 in a 0700 dir) that serves as
a fallback (stale=true) when the upstream fails.

Prices: the catalog gives USD per TOKEN (string); here they become USD per MILLION
tokens. A missing/negative/non-numeric price becomes None — unknown is not
free; a genuine "0" stays 0.

Tests inject the network via `fetch_catalog` (replaceable) or via
`_transport_factory` (httpx transport) — they never touch the real network.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable

import httpx

CATALOG_URL = "https://openrouter.ai/api/v1/models"
FETCH_TIMEOUT_SECS = 10.0
MAX_BODY_BYTES = 8 * 1024 * 1024
DEFAULT_TTL_HOURS = 6
MIN_SCORE = 0.35
DEFAULT_LIMIT = 5
MAX_LIMIT = 10

# Test seam: returns an httpx transport (e.g. MockTransport) or None (real network).
_transport_factory: Callable[[], httpx.AsyncBaseTransport | None] = lambda: None

# In-memory cache per data_dir: (fetched_at, already-parsed entries).
_MEM: dict[str, tuple[dt.datetime, list[dict[str, Any]]]] = {}


class CatalogError(Exception):
    """Failure fetching the catalog; `kind` is the code exposed in the API."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind  # "offline" | "upstream_error"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --- parsing --------------------------------------------------------------------


def _price(value: Any) -> float | None:
    """USD/token (string) → USD/Mtok. Missing, negative (the catalog uses "-1"
    for variable price), NaN/inf or non-numeric → None; never 0 for lack of data."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        num = float(value)
    except ValueError:
        return None
    if not math.isfinite(num) or num < 0:
        return None
    return round(num * 1e6, 6)


def parse_entry(raw: Any) -> dict[str, Any] | None:
    """One catalog entry → API dict (without `source`/`score`); None if
    malformed (no textual id)."""
    if not isinstance(raw, dict):
        return None
    mid = raw.get("id")
    if not isinstance(mid, str) or not mid.strip():
        return None
    name = raw.get("name")
    arch = raw.get("architecture")
    modalities = arch.get("input_modalities") if isinstance(arch, dict) else None
    pricing = raw.get("pricing")
    pricing = pricing if isinstance(pricing, dict) else {}
    params = raw.get("supported_parameters")
    params = params if isinstance(params, list) else []
    ctx = raw.get("context_length")
    open_weight = raw.get("is_open_weight")
    return {
        "id": mid.strip(),
        "name": name.strip() if isinstance(name, str) and name.strip() else mid.strip(),
        "context_window": (
            int(ctx) if isinstance(ctx, (int, float)) and not isinstance(ctx, bool)
            and math.isfinite(ctx) and ctx > 0 else None
        ),
        "input_price": _price(pricing.get("prompt")),
        "output_price": _price(pricing.get("completion")),
        "cached_input_price": _price(pricing.get("input_cache_read")),
        "vision": isinstance(modalities, list) and "image" in modalities,
        # Only a hint: the catalog does not say WHICH levels the model accepts.
        "reasoning_levels": (
            ["low", "medium", "high"]
            if "reasoning" in params or "include_reasoning" in params
            else []
        ),
        "open_weight": open_weight if isinstance(open_weight, bool) else None,
    }


def parse_catalog(payload: Any) -> list[dict[str, Any]]:
    """`{"data": [...]}` → valid entries (malformed ones are ignored)."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise CatalogError("upstream_error")
    return [e for e in (parse_entry(r) for r in data) if e is not None]


# --- normalization and matching --------------------------------------------------------

_DATE_SUFFIX = re.compile(r"[-_.]?(?:20\d{6}|\d{4}-\d{2}-\d{2})$")
_SEPARATORS = re.compile(r"[-_.:\s]+")


def tokens(text: str, *, is_name: bool = False) -> list[str]:
    """Lowercase, without vendor prefix (`vendor/` in the id, `Vendor: ` in the name)
    or date suffix; "-", "_", ".", ":" and space are equal separators."""
    text = text.lower().strip()
    if is_name and ": " in text:
        text = text.split(": ", 1)[1]
    text = text.rpartition("/")[2]
    text = _DATE_SUFFIX.sub("", text)
    return [t for t in _SEPARATORS.split(text) if t]


def _contains(hay: list[str], needle: list[str]) -> int:
    """0 = does not contain the contiguous subsequence; 1 = prefix; 2 = contained."""
    n = len(needle)
    if n > len(hay):
        return 0
    if hay[:n] == needle:
        return 1
    return 2 if any(hay[i : i + n] == needle for i in range(1, len(hay) - n + 1)) else 0


def score_tokens(q: list[str], cand: list[str]) -> float:
    """1.0 = equal; prefix/containment (in tokens) 0.45..0.95 depending on the fraction
    covered; otherwise Jaccard of the tokens."""
    if not q or not cand:
        return 0.0
    if q == cand:
        return 1.0
    short, long_ = (q, cand) if len(q) <= len(cand) else (cand, q)
    where = _contains(long_, short)
    if where:
        ratio = len("".join(short)) / max(1, len("".join(long_)))
        return (0.55 if where == 1 else 0.45) + 0.4 * ratio
    a, b = set(q), set(cand)
    return len(a & b) / len(a | b)


def match(entries: list[dict[str, Any]], q: str, limit: int) -> list[dict[str, Any]]:
    """Best `limit` (1..10) entries for `q`, score >= MIN_SCORE, by score
    desc and then name."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    qt = tokens(q)
    scored: list[dict[str, Any]] = []
    for e in entries:
        s = max(
            score_tokens(qt, tokens(e["id"])),
            score_tokens(qt, tokens(e["name"], is_name=True)),
        )
        if s >= MIN_SCORE:
            scored.append({"source": "openrouter", **e, "score": round(min(s, 1.0), 4)})
    scored.sort(key=lambda m: (-m["score"], m["name"].lower(), m["id"]))
    return scored[:limit]


# --- rede ---------------------------------------------------------------------------


async def fetch_catalog() -> list[dict[str, Any]]:
    """Simple GET of the fixed URL (no redirect, 10s, body <= 8 MB) → parsed
    entries. Raises CatalogError("offline") on transport failure and
    ("upstream_error") on status != 200, non-JSON type, oversized body or garbage."""
    try:
        async with httpx.AsyncClient(
            timeout=FETCH_TIMEOUT_SECS,
            follow_redirects=False,
            transport=_transport_factory(),
        ) as client:
            async with client.stream(
                "GET", CATALOG_URL, headers={"Accept": "application/json"}
            ) as resp:
                if resp.status_code != 200:
                    raise CatalogError("upstream_error")
                if "json" not in resp.headers.get("content-type", "").lower():
                    raise CatalogError("upstream_error")
                declared = resp.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
                    raise CatalogError("upstream_error")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BODY_BYTES:  # abort the stream
                        raise CatalogError("upstream_error")
    except httpx.HTTPError as exc:
        raise CatalogError("offline") from exc
    try:
        payload = json.loads(bytes(body))
    except ValueError as exc:
        raise CatalogError("upstream_error") from exc
    return parse_catalog(payload)


# --- cache (memory + disk) ------------------------------------------------------------


def _disk_path(data_dir: Path) -> Path:
    return data_dir / "catalog" / "openrouter.json"


def _write_disk(data_dir: Path, fetched_at: dt.datetime, entries: list[dict[str, Any]]) -> None:
    """Atomic write: tmp 0600 in the same dir + rename; dir 0700."""
    path = _disk_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".openrouter.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:  # mkstemp already creates 0600
            json.dump({"fetched_at": fetched_at.isoformat(), "data": entries}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_disk(data_dir: Path) -> tuple[dt.datetime, list[dict[str, Any]]] | None:
    """Disk copy → (fetched_at, entries); None if missing/unreadable.
    Re-parses each entry: the file is treated as untrusted."""
    try:
        doc = json.loads(_disk_path(data_dir).read_text(encoding="utf-8"))
        when = dt.datetime.fromisoformat(doc["fetched_at"])
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.UTC)
        entries = [e for e in (parse_entry(r) for r in doc["data"]) if e is not None]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return when, entries


def reset_memory() -> None:
    _MEM.clear()


async def suggest(
    data_dir: Path,
    q: str,
    limit: int = DEFAULT_LIMIT,
    *,
    enabled: bool = True,
    ttl_hours: float = DEFAULT_TTL_HOURS,
) -> dict[str, Any]:
    """Full endpoint response: matches + fetched_at + stale + error."""

    def out(
        entries: list[dict[str, Any]], when: dt.datetime | None, stale: bool, error: str | None
    ) -> dict[str, Any]:
        return {
            "matches": match(entries, q, limit),
            "fetched_at": when.isoformat() if when else None,
            "stale": stale,
            "error": error,
        }

    if not enabled:
        return out([], None, False, "disabled")
    ttl = dt.timedelta(hours=ttl_hours)
    key = str(data_dir)
    cached = _MEM.get(key)
    if cached is None:
        disk = _read_disk(data_dir)
        if disk is not None:
            cached = _MEM[key] = disk
    if cached is not None and _now() - cached[0] < ttl:
        return out(cached[1], cached[0], False, None)
    try:
        entries = await fetch_catalog()
    except CatalogError as exc:
        if cached is not None:  # old, but better than nothing
            return out(cached[1], cached[0], True, exc.kind)
        return out([], None, False, exc.kind)
    when = _now()
    _MEM[key] = (when, entries)
    try:
        _write_disk(data_dir, when, entries)
    except OSError:  # disk is only a fallback; does not take down the response
        pass
    return out(entries, when, False, None)
