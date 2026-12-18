"""Dashboard definition (``dashboards/<id>.yaml``): parsing and validation.

``slug`` is the permanent public address: generated once at creation
(``<title-slug>-<6 random chars>``) and never changed by edits. Only
``regenerate_slug`` replaces it.
"""

from __future__ import annotations

import copy
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import yaml

from .widgets import ACCEPTED, PLANNED, validate_source

ACCESS_MODES = ("private", "public", "restricted")
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}-[a-z0-9]{6}$")
_SUFFIX_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_MAX_COORD = 1000

# Automatic refresh (time-based republish). "off" = only when the vault changes.
REFRESH_SECONDS: dict[str, int] = {"30s": 30, "1m": 60, "5m": 300, "15m": 900, "1h": 3600}
REFRESH_VALUES = ("off", *REFRESH_SECONDS)
_REFRESH_HINT = "deve ser um de " + ", ".join(REFRESH_VALUES)


class DashboardError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def slugify(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", norm.lower()).strip("-")[:48].strip("-")
    return s or "dashboard"


def new_slug(title: str) -> str:
    return f"{slugify(title)}-{''.join(secrets.choice(_SUFFIX_ALPHABET) for _ in range(6))}"


def refresh_seconds(value: str | None) -> int | None:
    """Seconds for a refresh value; ``None`` for off/inherit/absent."""
    return REFRESH_SECONDS.get(value) if isinstance(value, str) else None


def effective_refresh(d: "Dashboard", w: "Widget") -> int | None:
    """Seconds between recomputes of ``w`` (None = never by time): widget value, else the dashboard's."""
    own = w.config.get("refresh")
    if own in (None, "inherit"):
        return refresh_seconds(d.refresh)
    return refresh_seconds(own)


@dataclass
class Widget:
    id: str
    type: str
    source: Any = None  # str path, or {tables, query} for query widgets
    config: dict[str, Any] = field(default_factory=dict)
    x: int = 0
    y: int = 0
    w: int = 4
    h: int = 3

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "type": self.type}
        if self.source:
            out["source"] = copy.deepcopy(self.source)
        out.update(config=copy.deepcopy(self.config), x=self.x, y=self.y, w=self.w, h=self.h)
        return out


@dataclass
class Access:
    mode: str = "private"
    groups: list[str] = field(default_factory=list)
    users: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "groups": list(self.groups), "users": list(self.users)}


@dataclass
class Dashboard:
    id: str
    title: str
    slug: str
    widgets: list[Widget] = field(default_factory=list)
    access: Access = field(default_factory=Access)
    updated_at: str = ""
    refresh: str = "off"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "slug": self.slug, "refresh": self.refresh,
            "widgets": [w.to_dict() for w in self.widgets],
            "access": self.access.to_dict(), "updated_at": self.updated_at,
        }

    def refresh_interval(self) -> int | None:
        """Smallest effective widget refresh (seconds), or None when nothing refreshes by time."""
        vals = [v for w in self.widgets if (v := effective_refresh(self, w))]
        return min(vals) if vals else None

    def content_fingerprint(self) -> list[dict[str, Any]]:
        """Layout + widget data (what bumps ``updated_at``); title/access do not."""
        return [w.to_dict() for w in self.widgets]


def _int(v: Any, name: str, lo: int, errs: list[str], where: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not (lo <= v <= _MAX_COORD):
        errs.append(f"{where}: '{name}' deve ser inteiro entre {lo} e {_MAX_COORD}")
        return lo
    return v


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def config_errors(typ: Any, config: dict[str, Any]) -> list[str]:
    """PT-BR errors for the md-widget config keys (``note`` trecho, ``slides``)."""
    errs: list[str] = []
    if typ == "note":
        sec = config.get("section")
        if sec is not None and (not isinstance(sec, str) or len(sec) > 200):
            errs.append("config.section deve ser texto de até 200 caracteres")
        if "include_children" in config and not isinstance(config["include_children"], bool):
            errs.append("config.include_children deve ser true ou false")
    elif typ == "slides":
        ml = config.get("max_level")
        if ml is not None and (isinstance(ml, bool) or not isinstance(ml, int) or not 1 <= ml <= 6):
            errs.append("config.max_level deve ser inteiro entre 1 e 6")
        iv = config.get("interval")
        if iv is not None and iv not in ("auto", "manual") and (
            isinstance(iv, bool) or not isinstance(iv, int) or not 5 <= iv <= 300
        ):
            errs.append("config.interval deve ser auto, manual ou segundos (inteiro de 5 a 300)")
        sp = config.get("speed")
        if sp is not None and (not _num(sp) or not 0.5 <= sp <= 2):
            errs.append("config.speed deve ser número entre 0.5 e 2")
        gp = config.get("grouping")
        if gp is not None and gp not in ("auto", "per_heading"):
            errs.append("config.grouping deve ser auto ou per_heading")
        tw = config.get("target_words")
        if tw is not None and (isinstance(tw, bool) or not isinstance(tw, int) or not 40 <= tw <= 400):
            errs.append("config.target_words deve ser inteiro entre 40 e 400")
        if "include_intro" in config and not isinstance(config["include_intro"], bool):
            errs.append("config.include_intro deve ser true ou false")
    return errs


def parse_widget(raw: Any, errs: list[str], index: int = 0) -> Widget | None:
    where = f"widget #{index + 1}"
    if not isinstance(raw, dict):
        errs.append(f"{where}: deve ser um mapa")
        return None
    wid = raw.get("id")
    if not isinstance(wid, str) or not _ID_RE.match(wid):
        errs.append(f"{where}: 'id' inválido (slug minúsculo, ex.: vendas-1)")
        return None
    where = f"widget {wid}"
    typ = raw.get("type")
    if typ in ACCEPTED:
        pass
    elif typ in PLANNED:
        errs.append(f"{where}: tipo {typ!r} ainda não implementado (aceitos: {', '.join(sorted(ACCEPTED))})")
    else:
        errs.append(f"{where}: tipo desconhecido {typ!r} (aceitos: {', '.join(sorted(ACCEPTED))})")
    source = raw.get("source")
    if typ in ACCEPTED and (err := validate_source(typ, source)) is not None:
        errs.append(f"{where}: source: {err}")
        source = None
    elif typ not in ACCEPTED and source is not None and not isinstance(source, (str, dict)):
        source = None
    config = raw.get("config") or {}
    if not isinstance(config, dict):
        errs.append(f"{where}: 'config' deve ser um mapa")
        config = {}
    wr = config.get("refresh")
    if wr is not None and wr != "inherit" and wr not in REFRESH_VALUES:
        errs.append(f"{where}: config.refresh {_REFRESH_HINT} ou inherit")
    errs.extend(f"{where}: {e}" for e in config_errors(typ, config))
    title = raw.get("title")
    if isinstance(title, str) and title.strip():  # top-level title is shorthand for config.title
        config = {**config, "title": title.strip()}
    return Widget(
        id=wid, type=str(typ), source=source, config=config,
        x=_int(raw.get("x", 0), "x", 0, errs, where), y=_int(raw.get("y", 0), "y", 0, errs, where),
        w=_int(raw.get("w", 4), "w", 1, errs, where), h=_int(raw.get("h", 3), "h", 1, errs, where),
    )


def parse_access(raw: Any, errs: list[str]) -> Access:
    if raw is None:
        return Access()
    if not isinstance(raw, dict):
        errs.append("access: deve ser um mapa")
        return Access()
    mode = raw.get("mode", "private")
    if mode not in ACCESS_MODES:
        errs.append(f"access.mode deve ser um de {', '.join(ACCESS_MODES)}")
        mode = "private"
    lists: dict[str, list[str]] = {}
    for key in ("groups", "users"):
        val = raw.get(key) or []
        if not isinstance(val, list) or not all(isinstance(i, str) and i for i in val):
            errs.append(f"access.{key} deve ser uma lista de textos")
            val = []
        lists[key] = list(val)
    return Access(mode=mode, groups=lists["groups"], users=lists["users"])


def from_dict(doc: Any) -> Dashboard:
    errs: list[str] = []
    if not isinstance(doc, dict):
        raise DashboardError(["o dashboard deve ser um mapa YAML"])
    did = doc.get("id")
    if not isinstance(did, str) or not _ID_RE.match(did):
        errs.append("'id' inválido (slug minúsculo, ex.: vendas)")
    title = doc.get("title")
    if not isinstance(title, str) or not title.strip():
        errs.append("'title' é obrigatório")
    slug = doc.get("slug") or ""
    if slug and (not isinstance(slug, str) or not _SLUG_RE.match(slug)):
        errs.append("'slug' inválido")
        slug = ""
    raw_widgets = doc.get("widgets") or []
    widgets: list[Widget] = []
    if not isinstance(raw_widgets, list):
        errs.append("'widgets' deve ser uma lista")
        raw_widgets = []
    for i, rw in enumerate(raw_widgets):
        if (w := parse_widget(rw, errs, i)) is not None:
            widgets.append(w)
    ids = [w.id for w in widgets]
    errs.extend(f"widget {i}: id duplicado" for i in sorted({i for i in ids if ids.count(i) > 1}))
    access = parse_access(doc.get("access"), errs)
    refresh = doc.get("refresh", "off")
    if refresh is None:
        refresh = "off"
    if refresh not in REFRESH_VALUES:
        errs.append(f"'refresh' {_REFRESH_HINT}")
        refresh = "off"
    updated = doc.get("updated_at") or ""
    if errs:
        raise DashboardError(errs)
    return Dashboard(
        id=str(did), title=str(title).strip(), slug=str(slug), widgets=widgets,
        access=access, updated_at=str(updated), refresh=str(refresh),
    )


def load_yaml(text: str) -> Dashboard:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise DashboardError([f"YAML inválido: {e}"]) from e
    return from_dict(doc)


def dump_yaml(d: Dashboard) -> str:
    return yaml.safe_dump(d.to_dict(), sort_keys=False, allow_unicode=True)
