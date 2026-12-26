# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""SharePoint connector (Microsoft Graph app-only) → local index with ACL.

Flow: configured sites → document libraries → delta (`/root/delta`, persisted
token) → download → extraction to markdown → item ACL → index.

PERMISSION TRIMMING (fail closed):
  * the ACL is resolved per item (`/permissions`, already includes inherited) and stored
    alongside the document; the query filters by it (knowledge.py), never afterwards;
  * unresolved/empty ACL ⇒ the document is NOT indexed (or is removed) ⇒
    nobody sees it. `anonymous`/`organization` links do NOT grant access;
  * the Graph delta does not notify permission-only changes ⇒ each run
    re-reads the expired ACLs (`acl_refresh_minutes`) and the query ignores ACLs older
    than `acl_max_age_hours` (stalled sync ⇒ content disappears, does not leak).

THE CRAWL MUST NOT STALL THE GATEWAY: it shares the event loop with every
request, so parsing runs in a child process (kb_extract_child.py) and index
writes run in threads. The delta cursor is saved per page, so a restart resumes.
Progress goes to `<data_dir>/logs/sharepoint-sync.log` (item ids, never names).
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import re
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlparse

from .graph import TRANSIENT, GraphClient, GraphError
from .kb_extract_child import extract_in_child
from .kb_extractors import SUPPORTED, ExtractError
from .knowledge import title_of

if TYPE_CHECKING:
    from .enterprise import Enterprise

log = logging.getLogger(__name__)

_READ_ROLES = {"read", "write", "owner"}
_GUID = r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
_CLAIM_GROUP_RE = re.compile(rf"(?:federateddirectoryclaimprovider|tenant)\|({_GUID})(?:_o)?$")
_CLAIM_USER_RE = re.compile(r"i:0#\.f\|membership\|(.+)$", re.IGNORECASE)


def setup_sync_log(log_dir: Path) -> None:
    """Own rotating file: the service journal needs root to read."""
    for old in [h for h in log.handlers if isinstance(h, RotatingFileHandler)]:
        log.removeHandler(old)
        old.close()
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / "sharepoint-sync.log", maxBytes=2_000_000, backupCount=3, delay=True,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def _role_grants_read(roles: list[Any]) -> bool:
    for r in roles:
        low = str(r).lower()
        if low in _READ_ROLES or (low.startswith("sp.") and low != "sp.limited access"):
            return True
    return False


def identity_keys(ident: dict[str, Any] | None) -> set[str]:
    """A Graph identity (grantedToV2 & similar) → ACL keys."""
    out: set[str] = set()
    if not isinstance(ident, dict):
        return out
    user = ident.get("user") or ident.get("siteUser")
    if isinstance(user, dict):
        if user.get("id") and _re_guid(str(user["id"])):
            out.add(f"oid:{str(user['id']).lower()}")
        for key in ("email", "userPrincipalName"):
            if user.get(key):
                out.add(f"upn:{str(user[key]).lower()}")
        login = str(user.get("loginName") or "")
        m = _CLAIM_GROUP_RE.search(login)
        if m:
            out.add(f"grp:{m.group(1).lower()}")
        else:
            m = _CLAIM_USER_RE.search(login)
            if m:
                out.add(f"upn:{m.group(1).lower()}")
    group = ident.get("group")
    if isinstance(group, dict) and group.get("id"):
        out.add(f"grp:{str(group['id']).lower()}")
    # siteGroup (legacy SharePoint group) is NOT expandable via Graph → ignored
    return out


def _re_guid(value: str) -> bool:
    return re.fullmatch(_GUID, value) is not None


def acl_from_permissions(perms: list[dict[str, Any]]) -> list[str]:
    keys: set[str] = set()
    for perm in perms:
        if not _role_grants_read(perm.get("roles") or []):
            continue
        link = perm.get("link")
        if isinstance(link, dict) and link.get("scope") not in ("users", None):
            continue  # anonymous / organization: link aberto NÃO concede acesso
        sources: list[Any] = [perm.get("grantedToV2")]
        sources += list(perm.get("grantedToIdentitiesV2") or [])
        for src in sources:
            keys |= identity_keys(src)
    return sorted(keys)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "lib"


def _doc_path(item: dict[str, Any], site_prefix: str) -> str:
    """Readable, stable path: from the webUrl (delta does not bring parentReference.path)."""
    name = str(item.get("name") or item.get("id"))
    web = str(item.get("webUrl") or "")
    if web:
        path = unquote(urlparse(web).path).strip("/")
        if site_prefix and path.lower().startswith(site_prefix.lower()):
            path = path[len(site_prefix):].strip("/")
        if path:
            return path
    return f"{item.get('id')}/{name}"


MAX_FILE_ATTEMPTS = 5  # one per sync; an edit to the file starts over


class SharepointSync:
    SOURCE = "sharepoint"

    def __init__(self, ent: "Enterprise") -> None:
        self._ent = ent
        self._purged: set[str] = set()

    async def resolve_acl(self, graph: GraphClient, drive_id: str, item_id: str) -> list[str] | None:
        """None = could not prove who may read (⇒ fail closed)."""
        perms: list[dict[str, Any]] = []
        try:
            async for page in graph.pages(f"/drives/{drive_id}/items/{item_id}/permissions"):
                perms.extend(p for p in page.get("value", []) if isinstance(p, dict))
        except GraphError:
            return None
        acl = acl_from_permissions(perms)
        return acl or None

    async def run(self) -> dict[str, Any]:
        ent = self._ent
        cfg = ent.sp_config()
        if not cfg.ready:
            raise GraphError("SharePoint not configured")
        if not ent.estore.sync_begin(self.SOURCE):
            return {"skipped": "already running"}
        stats: dict[str, Any] = {
            "drives": 0, "indexed": 0, "removed": 0, "unchanged": 0,
            "skipped": 0, "acl_unresolved": 0, "acl_refreshed": 0, "errors": 0, "pending": 0,
        }
        try:
            async with ent.http_factory() as http:
                graph = ent.sharepoint_graph(http)
                if graph is None:
                    raise GraphError("SharePoint app secret not configured")
                self._purged.clear()
                log.info("sync start: %d site(s)", len(cfg.sites))
                await graph._ensure_token()  # a bad secret is one error, not one per site
                failed: list[tuple[str, GraphError]] = []
                for site in cfg.sites:
                    try:
                        await self._sync_site(graph, cfg, site, stats)
                    except GraphError as exc:  # the other sites still get their turn
                        log.warning("site %s failed: %s", site, exc)
                        failed.append((site, exc))
                if failed:
                    raise GraphError("; ".join(f"{s}: {e}" for s, e in failed)[:500], failed[0][1].status)
            stats["removed"] += await asyncio.to_thread(self.prune, drop_rows=True)
            ent.estore.sync_end(self.SOURCE, "ok", stats=stats)
            log.info("sync ok: %s", stats)
        except GraphError as exc:
            log.warning("sync failed: %s", exc)
            await asyncio.to_thread(self.prune, drop_rows=True)
            ent.estore.sync_end(self.SOURCE, "error", str(exc), stats)
            raise
        except Exception as exc:  # never leaves running=1 stuck
            log.exception("sync failed")
            await asyncio.to_thread(self.prune, drop_rows=True)
            ent.estore.sync_end(self.SOURCE, "error", type(exc).__name__, stats)
            raise
        return stats

    def prune(self, *, drop_rows: bool) -> int:
        """Removes from the index every library that left the saved selection. Never
        depends on Graph. ``drop_rows=False`` (a sync is running) keeps the drive row
        so that the pass still finds what it re-inserted when it prunes at the end."""
        ent = self._ent
        cfg = ent.sp_config()
        removed = 0
        for drive in ent.estore.list_drives():
            if cfg.wants_drive(drive["site"], drive["drive_id"], drive["library"]):
                continue
            removed += ent.index.delete_ns("sp", drive["slug"])
            if drop_rows:
                ent.estore.delete_drive(drive["drive_id"])
            else:
                self._purged.add(drive["drive_id"])
                ent.estore.clear_drive_delta(drive["drive_id"])
        return removed

    async def _sync_site(self, graph: GraphClient, cfg: Any, site: str, stats: dict[str, Any]) -> None:
        info = await graph.get_json(f"/sites/{site}")
        site_id = str(info.get("id") or "")
        web = urlparse(str(info.get("webUrl") or "")).path.strip("/")
        if not site_id:
            raise GraphError(f"site not found: {site}")
        async for page in graph.pages(f"/sites/{site_id}/drives"):
            for d in page.get("value", []):
                if d.get("driveType") not in (None, "documentLibrary"):
                    continue
                if not cfg.wants_drive(site, str(d.get("id", "")), str(d.get("name", ""))):
                    continue
                row = self._ent.estore.get_drive(str(d["id"]))
                if row is None:
                    base = _slug(f"{site.split('/')[-1]}-{d.get('name', '')}")
                    slug, n = base, 2
                    while self._ent.estore.slug_taken(slug):
                        slug, n = f"{base}-{n}", n + 1
                    row = self._ent.estore.upsert_drive(
                        str(d["id"]), slug, site, str(d.get("name", ""))
                    )
                stats["drives"] += 1
                await self._sync_drive(graph, cfg, row, web, stats)

    async def _sync_drive(
        self, graph: GraphClient, cfg: Any, drive: dict[str, Any], site_prefix: str,
        stats: dict[str, Any],
    ) -> None:
        ent = self._ent
        drive_id, slug = drive["drive_id"], drive["slug"]
        url = drive["delta_link"] or f"/drives/{drive_id}/root/delta"
        delta_link = ""
        log.info("drive %s: start (%s)", slug, "incremental/resume" if drive["delta_link"] else "full")
        await self._retry_pending(graph, cfg, drive_id, slug, site_prefix, stats)
        try:
            async for page in graph.pages(url):
                for item in page.get("value", []):
                    await self._apply_item(graph, cfg, drive_id, slug, item, site_prefix, stats)
                delta_link = str(page.get("@odata.deltaLink") or delta_link)
                cursor = str(page.get("@odata.nextLink") or "")
                if cursor and drive_id not in self._purged:
                    ent.estore.set_drive_cursor(drive_id, cursor)
                ent.estore.sync_progress(self.SOURCE, stats)
        except GraphError as exc:
            # 410 = resyncRequired; 400/404 = expired page cursor: restart from scratch
            if exc.status in (400, 404, 410) and drive["delta_link"]:
                ent.estore.clear_drive_delta(drive_id)
                drive = {**drive, "delta_link": ""}
                return await self._sync_drive(graph, cfg, drive, site_prefix, stats)
            raise
        await self._refresh_acls(graph, cfg, drive_id, slug, stats)
        stats["acl_unresolved"] += ent.index.count_unresolved(slug)
        stats["pending"] += ent.estore.sp_pending_count(drive_id)
        if drive_id in self._purged:  # deselected mid-pass: next time, from scratch
            delta_link = ""
        ent.estore.set_drive_delta(drive_id, delta_link, ent.index.count("sp", slug))
        await asyncio.to_thread(ent.index.checkpoint)
        log.info("drive %s: done, %d document(s)", slug, ent.index.count("sp", slug))

    async def _retry_pending(
        self, graph: GraphClient, cfg: Any, drive_id: str, slug: str, site_prefix: str, stats: dict[str, Any],
    ) -> None:
        """Files that failed before: the delta feed only repeats a file when somebody edits it."""
        ent = self._ent
        for item_id in ent.estore.sp_pending(drive_id, MAX_FILE_ATTEMPTS):
            try:
                item = await graph.get_json(f"/drives/{drive_id}/items/{item_id}")
            except GraphError as exc:
                if exc.status != 404:
                    ent.estore.sp_pending_add(drive_id, item_id, str(exc), fresh=False)
                    if exc.status in (0, 401) or exc.status in TRANSIENT:
                        return  # Graph itself is failing: do not spend the other files' attempts
                    continue
                item = {"id": item_id, "deleted": {}}
            before = stats["errors"]
            await self._apply_item(graph, cfg, drive_id, slug, item, site_prefix, stats, retry=True)
            if stats["errors"] == before:  # indexed, unchanged or no longer eligible
                ent.estore.sp_pending_done(drive_id, item_id)

    async def _apply_item(
        self, graph: GraphClient, cfg: Any, drive_id: str, slug: str, item: dict[str, Any],
        site_prefix: str, stats: dict[str, Any], *, retry: bool = False,
    ) -> None:
        ent = self._ent
        item_id = str(item.get("id") or "")
        if not item_id:
            return
        if "deleted" in item:
            ent.estore.sp_pending_done(drive_id, item_id)
            stats["removed"] += await asyncio.to_thread(ent.index.delete_by_ext_id, slug, item_id)
            return
        if "file" not in item:
            return  # folder/root: inherited comes in each file's ACL
        name = str(item.get("name") or "")
        if not name.lower().endswith(SUPPORTED):
            stats["skipped"] += 1
            return
        if int(item.get("size") or 0) > cfg.max_file_mb * 1024 * 1024:
            stats["skipped"] += 1
            return
        mtime = str(item.get("lastModifiedDateTime") or "")
        path = _doc_path(item, site_prefix)
        existing = ent.index.find_by_ext_id(slug, item_id)
        if existing and existing["mtime"] == mtime and existing["path"] == path:
            stats["unchanged"] += 1
            return
        ext = os.path.splitext(name)[1].lower()
        log.info("item %s %s %s bytes: start", item_id, ext, item.get("size"))
        started = time.monotonic()
        try:
            data = await graph.download(
                f"/drives/{drive_id}/items/{item_id}/content", cfg.max_file_mb * 1024 * 1024
            )
            body = await extract_in_child(name, data)
        except (GraphError, ExtractError) as exc:
            log.warning("item %s skipped after %.1fs (%s)", item_id, time.monotonic() - started, exc)
            stats["errors"] += 1
            ent.estore.sp_pending_add(drive_id, item_id, str(exc), fresh=not retry)
            return
        ent.estore.sp_pending_done(drive_id, item_id)
        log.info("item %s: %d chars in %.1fs", item_id, len(body), time.monotonic() - started)
        if not body.strip():
            stats["skipped"] += 1
            return
        if existing and existing["path"] != path:
            await asyncio.to_thread(ent.index.delete_doc_id, int(existing["id"]))  # renomeado/movido
        acl = await self.resolve_acl(graph, drive_id, item_id)
        if not acl:
            # without a proven ACL ⇒ index INVISIBLE (empty acl = nobody sees) and let the
            # next run's re-read try again — delta does not repeat the item
            pass
        await asyncio.to_thread(
            ent.index.upsert_doc, "sp", slug, path, title_of(path, body) if body.lstrip().startswith("#") else name,
            body, url=str(item.get("webUrl") or ""), ext_id=item_id, mtime=mtime,
            acl=acl or [], acl_checked_at=_now().isoformat() if acl else "",
        )
        stats["indexed"] += 1

    async def _refresh_acls(
        self, graph: GraphClient, cfg: Any, drive_id: str, slug: str, stats: dict[str, Any]
    ) -> None:
        ent = self._ent
        cutoff = (_now() - _dt.timedelta(minutes=cfg.acl_refresh_minutes)).isoformat()
        for doc in await asyncio.to_thread(ent.index.docs_for_ns, "sp", slug):
            if doc["acl_checked_at"] and doc["acl_checked_at"] >= cutoff:
                continue
            acl = await self.resolve_acl(graph, drive_id, str(doc["ext_id"]))
            if not acl:
                # fail closed: empty ACL = invisible; checked_at '' = retry on the next run
                await asyncio.to_thread(ent.index.set_acl, int(doc["id"]), [], "")
                continue
            await asyncio.to_thread(ent.index.set_acl, int(doc["id"]), acl, _now().isoformat())
            stats["acl_refreshed"] += 1
