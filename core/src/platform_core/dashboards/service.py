"""DashboardService: vault-backed definitions (``dashboards/<id>.yaml``).

Same storage rules as workflows: the YAML in the vault is the only store
(written through ``vault.write_file`` for hooks/history), no second database.

Invariants kept here, not in callers:
* ``slug`` is generated on creation and survives every save/edit; only
  ``regenerate_slug`` replaces it.
* ``updated_at`` (UTC ISO) moves whenever the widget layout or a widget's
  data/config changes, never for title/access-only edits or no-op saves.
"""

from __future__ import annotations

import re
import secrets
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from . import widgets as widget_registry
from .model import (
    Dashboard, DashboardError, Widget, dump_yaml, from_dict, load_yaml, new_slug, now_iso,
    parse_widget, slugify, _SLUG_RE,
)

log = logging.getLogger(__name__)

DASHBOARD_DIR = "dashboards"
_PATCHABLE = ("type", "title", "source", "config", "x", "y", "w", "h")


class DashboardService:
    def __init__(
        self,
        vault_root: Callable[[], Path],
        *,
        allowed: Callable[[], bool] = lambda: True,
    ) -> None:
        self._vault_root = vault_root
        # Group permission (``can_dashboards``), re-read on every call.
        self.allowed = allowed
        # ``listener(did, kind, slug)`` after every persisted change. kind:
        # "content" (layout/widget data), "access", "slug" (slug = the old one),
        # "deleted" (slug = the removed one). Used by the publisher.
        self._listeners: list[Callable[[str, str, str | None], None]] = []

    def add_listener(self, fn: Callable[[str, str, str | None], None]) -> None:
        self._listeners.append(fn)

    def _emit(self, did: str, kind: str, slug: str | None = None) -> None:
        for fn in list(self._listeners):
            try:
                fn(did, kind, slug)
            except Exception:  # noqa: BLE001 — a listener must never break a save
                log.exception("dashboard listener failed")

    # -- storage -------------------------------------------------------------

    def _dir(self) -> Path:
        return self._vault_root() / DASHBOARD_DIR

    def _path(self, did: str) -> Path:
        return self._dir() / f"{did}.yaml"

    def get_text(self, did: str) -> str:
        p = self._path(did)
        if not p.is_file():
            raise FileNotFoundError(f"dashboard not found: {did}")
        return p.read_text(encoding="utf-8")

    def get(self, did: str) -> Dashboard:
        return load_yaml(self.get_text(did))

    def _existing_slug(self, did: str) -> str:
        """Slug already stored for ``did`` (even if the rest of the file is invalid)."""
        try:
            doc = yaml.safe_load(self.get_text(did))
        except (FileNotFoundError, yaml.YAMLError, OSError):
            return ""
        slug = doc.get("slug") if isinstance(doc, dict) else ""
        return slug if isinstance(slug, str) and _SLUG_RE.match(slug) else ""

    def _try_get(self, did: str) -> Dashboard | None:
        try:
            return self.get(did)
        except (FileNotFoundError, DashboardError):
            return None

    def _write(self, d: Dashboard) -> Dashboard:
        d = from_dict(d.to_dict())  # never persist something the validator rejects
        from .. import vault

        vault.write_file(f"{DASHBOARD_DIR}/{d.id}.yaml", dump_yaml(d))
        return d

    # -- definitions ---------------------------------------------------------

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        d = self._dir()
        if not d.is_dir():
            return out
        for p in sorted(d.glob("*.yaml")):
            item: dict[str, Any] = {"id": p.stem}
            try:
                dash = load_yaml(p.read_text(encoding="utf-8"))
                item.update(
                    title=dash.title, slug=dash.slug, widgets=len(dash.widgets),
                    access=dash.access.mode, updated_at=dash.updated_at, valid=True,
                )
            except (DashboardError, OSError) as e:
                item.update(valid=False, errors=getattr(e, "errors", [str(e)]))
            out.append(item)
        return out

    def save(self, did: str, text: str) -> Dashboard:
        """Validate and write. The stored slug always wins over whatever ``text`` carries."""
        d = load_yaml(text)
        if d.id != did:
            raise DashboardError([f"id {d.id!r} must equal file name {did!r}"])
        prev = self._try_get(did)
        d.slug = self._existing_slug(did) or new_slug(d.title)
        if prev is not None and prev.content_fingerprint() == d.content_fingerprint() and prev.updated_at:
            d.updated_at = prev.updated_at
        else:
            d.updated_at = now_iso()
        out = self._write(d)
        self._emit(did, "content")
        return out

    def create(self, title: str, did: str | None = None) -> Dashboard:
        did = did or self._free_id(slugify(title))
        if self._path(did).exists():
            raise DashboardError([f"dashboard {did!r} already exists"])
        d = from_dict({"id": did, "title": title})
        d.slug = new_slug(d.title)
        d.updated_at = now_iso()
        return self._write(d)

    def _free_id(self, base: str) -> str:
        if not re.match(r"^[a-z]", base):
            base = f"d-{base}"
        cand = base[:64]
        while self._path(cand).exists():
            cand = f"{base[:57]}-{secrets.token_hex(3)}"
        return cand

    def delete(self, did: str) -> None:
        from .. import vault

        self.get_text(did)  # FileNotFoundError when absent
        slug = self._existing_slug(did)
        vault.delete(f"{DASHBOARD_DIR}/{did}.yaml")
        self._emit(did, "deleted", slug or None)

    def regenerate_slug(self, did: str) -> Dashboard:
        """Explicit "new address": the only operation that changes the slug."""
        d = self.get(did)
        old = d.slug
        d.slug = new_slug(d.title)
        out = self._write(d)
        self._emit(did, "slug", old)
        return out

    def set_access(self, did: str, access: dict[str, Any]) -> Dashboard:
        d = self.get(did)
        raw = d.to_dict()
        raw["access"] = access
        d.access = from_dict(raw).access  # title/access edits do not touch updated_at
        out = self._write(d)
        self._emit(did, "access")
        return out

    # -- widgets -------------------------------------------------------------

    def _touch(self, d: Dashboard) -> Dashboard:
        d.updated_at = now_iso()
        out = self._write(d)
        self._emit(d.id, "content")
        return out

    def add_widget(self, did: str, widget: dict[str, Any]) -> Dashboard:
        d = self.get(did)
        raw = dict(widget)
        raw.setdefault("id", self._free_widget_id(d, str(raw.get("type") or "widget")))
        errs: list[str] = []
        w = parse_widget(raw, errs)
        if w is None or errs:
            raise DashboardError(errs)
        if any(x.id == w.id for x in d.widgets):
            raise DashboardError([f"widget {w.id}: id duplicado"])
        d.widgets.append(w)
        return self._touch(d)

    @staticmethod
    def _free_widget_id(d: Dashboard, base: str) -> str:
        have = {w.id for w in d.widgets}
        n = 1
        while f"{base}-{n}" in have:
            n += 1
        return f"{base}-{n}"

    def _find(self, d: Dashboard, wid: str) -> Widget:
        for w in d.widgets:
            if w.id == wid:
                return w
        raise KeyError(wid)

    def update_widget(self, did: str, wid: str, patch: dict[str, Any]) -> Dashboard:
        d = self.get(did)
        cur = self._find(d, wid)
        raw = cur.to_dict()
        raw.update({k: v for k, v in patch.items() if k in _PATCHABLE})
        errs: list[str] = []
        new = parse_widget(raw, errs)
        if new is None or errs:
            raise DashboardError(errs)
        d.widgets[d.widgets.index(cur)] = new
        return self._touch(d) if new.to_dict() != cur.to_dict() else d

    def remove_widget(self, did: str, wid: str) -> Dashboard:
        d = self.get(did)
        d.widgets.remove(self._find(d, wid))
        return self._touch(d)

    def set_data(self, did: str, wid: str, data: Any) -> Dashboard:
        """Store static data for a widget (``config.data``); bumps ``updated_at`` if it changed."""
        d = self.get(did)
        w = self._find(d, wid)
        if w.config.get("data") == data:
            return d
        w.config["data"] = data
        return self._touch(d)

    def list_app_widgets(self, folder: str) -> list[dict[str, Any]]:
        """Widgets of an app folder's ``_data.md`` (read-only)."""
        from . import app_import

        _, ws = app_import.read_app_widgets(self._vault_root(), folder)
        return [{k: w.get(k) for k in ("id", "title", "viz_type", "size", "query_tables")} for w in ws]

    def import_app_widget(
        self, did: str, folder: str, widget_id: str, position: dict[str, int] | None = None,
    ) -> Dashboard:
        """Copy an app widget into ``did`` (app untouched); default position = next free row."""
        from . import app_import

        d = self.get(did)
        rel, ws = app_import.read_app_widgets(self._vault_root(), folder)
        src = next((w for w in ws if w["id"] == widget_id), None)
        if src is None:
            raise KeyError(widget_id)
        raw = app_import.convert_widget(self._vault_root(), rel, src)
        base = slugify(widget_id)
        base = base if re.match(r"^[a-z]", base) else f"w-{base}"
        raw["id"] = base[:56] if not any(x.id == base for x in d.widgets) else self._free_widget_id(d, base[:56])
        pos = position or {}
        raw["x"] = pos.get("x", 0)
        raw["y"] = pos["y"] if "y" in pos else max((x.y + x.h for x in d.widgets), default=0)
        errs: list[str] = []
        w = parse_widget(raw, errs)
        if w is None or errs:
            raise DashboardError(errs)
        d.widgets.append(w)
        return self._touch(d)

    def resolve_widget(self, did: str, wid: str) -> dict[str, Any]:
        """Live data of one widget, from its own declared ``source`` only."""
        w = self._find(self.get(did), wid)
        return widget_registry.resolve(w.type, w.source, w.config)


__all__ = ["DashboardService", "DASHBOARD_DIR"]
