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
from .approvals import ApprovalStore, evaluate
from .model import (
    Dashboard, DashboardError, Widget, dump_yaml, from_dict, load_yaml, new_slug, now_iso,
    parse_widget, slugify, _SLUG_RE,
)

log = logging.getLogger(__name__)

DASHBOARD_DIR = "dashboards"
_PATCHABLE = ("type", "title", "source", "config", "x", "y", "w", "h")

# Who is asking. "ui" = a human in the web UI (owner session, via REST); "agent" =
# the agent tool / workflow stages / anything else. The default is "agent"
# (deny-by-default): an injected prompt must never be able to expose vault data
# without login. Agents may not (a) escalate access to ``public``, nor (b)/(c) add
# or change a widget ``source`` on a dashboard that is already ``public``.
_HINT = "peça ao usuário para fazer isso pela tela Publicar (interface web)."


def _deny(what: str) -> DashboardError:
    return DashboardError([f"ação negada ao agente: {what}. Isso exige aprovação humana; {_HINT}"])


class DashboardService:
    def __init__(
        self,
        vault_root: Callable[[], Path],
        *,
        allowed: Callable[[], bool] = lambda: True,
        approvals: ApprovalStore | None = None,
    ) -> None:
        self._vault_root = vault_root
        # Human decisions live outside the vault (see approvals.py). Without an
        # explicit store, an in-memory one (per instance) is used: never "no check".
        self.approvals = approvals if approvals is not None else ApprovalStore()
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

    # -- approvals -----------------------------------------------------------

    def effective(self, d: Dashboard) -> tuple[Dashboard, dict[str, Any] | None]:
        """``d`` as it may be exposed: access.mode = min(YAML, approved); plus pending_approval.

        ``d`` must come from a fresh read of the YAML (never cached).
        """
        eff, pending = evaluate(d, self.approvals.get(d.id))
        out = from_dict(d.to_dict())
        out.access.mode = eff
        return out, pending

    def pending_approval(self, did: str) -> dict[str, Any] | None:
        d = self._try_get(did)
        return self.effective(d)[1] if d is not None else None

    def _record(self, d: Dashboard, actor: str) -> None:
        """Remember a human decision. UI: current mode + sources. Agent: capped at ``restricted``
        and never touches a ``public`` record (it cannot approve nor revoke the human's public)."""
        if actor == "ui":
            self.approvals.set(d.id, d)
        elif d.access.mode != "public":
            self.approvals.set(d.id, d)

    def approve(self, did: str, actor: str = "agent") -> Dashboard:
        """Approve the current YAML state (access mode + sources); republishes via the listeners."""
        d = self.get(did)
        self._record(d, actor)
        self._emit(did, "access")
        return d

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
                eff, pending = evaluate(dash, self.approvals.get(p.stem))
                item.update(
                    title=dash.title, slug=dash.slug, widgets=len(dash.widgets),
                    access=dash.access.mode, effective_access=eff, pending_approval=pending,
                    updated_at=dash.updated_at, refresh=dash.refresh, valid=True,
                )
            except (DashboardError, OSError) as e:
                item.update(valid=False, errors=getattr(e, "errors", [str(e)]))
            out.append(item)
        return out

    @staticmethod
    def _guard_public_source(d: Dashboard, actor: str, what: str) -> None:
        if actor != "ui" and d.access.mode == "public":
            raise _deny(f"{what} em dashboard público (a fonte dos dados ficaria exposta sem login)")

    def save(self, did: str, text: str, actor: str = "agent") -> Dashboard:
        """Validate and write. The stored slug always wins over whatever ``text`` carries."""
        d = load_yaml(text)
        if d.id != did:
            raise DashboardError([f"id {d.id!r} must equal file name {did!r}"])
        prev = self._try_get(did)
        if actor != "ui":
            if d.access.mode == "public" and (prev is None or prev.access.mode != "public"):
                raise _deny("tornar o dashboard público")
            if d.access.mode == "public":
                old = {w.id: (w.type, w.source) for w in (prev.widgets if prev else [])}
                for w in d.widgets:
                    if w.source and old.get(w.id) != (w.type, w.source):
                        raise _deny(f"adicionar/alterar a fonte do widget {w.id!r} em dashboard público")
        d.slug = self._existing_slug(did) or new_slug(d.title)
        if prev is not None and prev.content_fingerprint() == d.content_fingerprint() and prev.updated_at:
            d.updated_at = prev.updated_at
        else:
            d.updated_at = now_iso()
        out = self._write(d)
        self._record(out, actor)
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
        self.approvals.delete(did)
        self._emit(did, "deleted", slug or None)

    def regenerate_slug(self, did: str) -> Dashboard:
        """Explicit "new address": the only operation that changes the slug."""
        d = self.get(did)
        old = d.slug
        d.slug = new_slug(d.title)
        out = self._write(d)
        self._emit(did, "slug", old)
        return out

    def rename(self, did: str, title: str) -> Dashboard:
        """Change the title only: slug/address and ``updated_at`` stay; the publisher republishes."""
        title = title.strip() if isinstance(title, str) else ""
        if not title:
            raise DashboardError(["o título não pode ficar vazio"])
        if len(title) > 80:
            raise DashboardError(["o título deve ter no máximo 80 caracteres"])
        d = self.get(did)
        if d.title == title:
            return d
        d.title = title
        out = self._write(d)
        self._emit(did, "content")
        return out

    def set_refresh(self, did: str, value: Any) -> Dashboard:
        """Dashboard-level auto refresh; like the title it never moves ``updated_at`` or the slug."""
        d = self.get(did)
        raw = d.to_dict()
        raw["refresh"] = value
        new = from_dict(raw).refresh  # validates (PT-BR errors)
        if new == d.refresh:
            return d
        d.refresh = new
        out = self._write(d)
        self._emit(did, "content")
        return out

    def set_access(self, did: str, access: dict[str, Any], actor: str = "agent") -> Dashboard:
        d = self.get(did)
        raw = d.to_dict()
        raw["access"] = access
        new_access = from_dict(raw).access
        if actor != "ui" and new_access.mode == "public" and d.access.mode != "public":
            raise _deny("tornar o dashboard público")
        d.access = new_access  # title/access edits do not touch updated_at
        out = self._write(d)
        self._record(out, actor)
        self._emit(did, "access")
        return out

    # -- widgets -------------------------------------------------------------

    def _touch(self, d: Dashboard, actor: str | None = None) -> Dashboard:
        d.updated_at = now_iso()
        out = self._write(d)
        if actor is not None:  # source-affecting edits: re-record the human decision
            self._record(out, actor)
        self._emit(d.id, "content")
        return out

    def add_widget(self, did: str, widget: dict[str, Any], actor: str = "agent") -> Dashboard:
        d = self.get(did)
        if widget.get("source"):
            self._guard_public_source(d, actor, "adicionar widget com fonte")
        raw = dict(widget)
        raw.setdefault("id", self._free_widget_id(d, str(raw.get("type") or "widget")))
        errs: list[str] = []
        w = parse_widget(raw, errs)
        if w is None or errs:
            raise DashboardError(errs)
        if any(x.id == w.id for x in d.widgets):
            raise DashboardError([f"widget {w.id}: id duplicado"])
        d.widgets.append(w)
        return self._touch(d, actor)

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

    def update_widget(self, did: str, wid: str, patch: dict[str, Any], actor: str = "agent") -> Dashboard:
        d = self.get(did)
        cur = self._find(d, wid)
        if ("source" in patch and patch["source"] != cur.source) or (
            cur.source and "type" in patch and patch["type"] != cur.type
        ):
            self._guard_public_source(d, actor, "alterar a fonte/tipo de um widget")
        raw = cur.to_dict()
        raw.update({k: v for k, v in patch.items() if k in _PATCHABLE})
        errs: list[str] = []
        new = parse_widget(raw, errs)
        if new is None or errs:
            raise DashboardError(errs)
        d.widgets[d.widgets.index(cur)] = new
        return self._touch(d, actor) if new.to_dict() != cur.to_dict() else d

    def remove_widget(self, did: str, wid: str, actor: str = "agent") -> Dashboard:
        d = self.get(did)
        d.widgets.remove(self._find(d, wid))
        return self._touch(d, actor)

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
        actor: str = "agent",
    ) -> Dashboard:
        """Copy an app widget into ``did`` (app untouched); default position = next free row."""
        from . import app_import

        d = self.get(did)
        self._guard_public_source(d, actor, "importar widget de app")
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
        return self._touch(d, actor)

    def resolve_widget(self, did: str, wid: str) -> dict[str, Any]:
        """Live data of one widget, from its own declared ``source`` only."""
        w = self._find(self.get(did), wid)
        return widget_registry.resolve(w.type, w.source, w.config)


__all__ = ["DashboardService", "DASHBOARD_DIR"]
