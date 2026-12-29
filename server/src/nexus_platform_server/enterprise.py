# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 5 aggregate — what the app exposes in `app.state.platform.enterprise`.

Gathers the effective config (toml + Admin overrides), store, index/KB, OIDC,
SharePoint and the scheduler (directory and SharePoint sync). The HTTP client
is a factory (`http_factory`) so tests can inject fake IdP/Graph.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as _dt
import logging
import time
from typing import Any

import httpx

from .auth import AuthService
from .config import PlatformConfig
from .db import PlatformStore
from .enterprise_config import GoogleConfig, M365Config, OidcConfig, SharepointConfig, apply_overrides
from .enterprise_store import EnterpriseStore
from .google import GoogleService
from .graph import GraphClient, GraphError
from .knowledge import Access, KnowledgeBase, KnowledgeIndex
from .m365 import M365Service
from .oidc import OidcService
from .security import decrypt_secret
from .sharepoint import SharepointSync, setup_sync_log

log = logging.getLogger(__name__)

ORG_OWNER = "__org__"
TICK_SECS = 60
# the scheduled SharePoint crawl waits after boot: a restart must leave the gateway usable
SP_BOOT_DELAY_SECS = 300


class Enterprise:
    def __init__(self, config: PlatformConfig, store: PlatformStore, auth: AuthService,
                 *, serve: bool = True) -> None:
        """``serve=False`` (the event producer, beside a running gateway): no start-up upkeep,
        only the connector services."""
        self.config = config
        self.store = store
        self.auth = auth
        self.estore = EnterpriseStore(store)
        if serve:
            self.estore.sync_reset_running()  # never from a second process: it would reset a live sync
        self.index = KnowledgeIndex(config.data_dir / "knowledge.db")
        self.kb = KnowledgeBase(
            config.data_dir / "kb", self.index, self.estore, config.enterprise.kb.max_doc_kb
        )
        self.http_factory = lambda: httpx.AsyncClient(timeout=httpx.Timeout(30.0))
        self.oidc = OidcService(self)
        self.sharepoint = SharepointSync(self)
        if serve:
            setup_sync_log(config.data_dir / "logs")
        self.m365 = M365Service(self)
        self.google = GoogleService(self)
        self._task: asyncio.Task | None = None
        self._started = time.monotonic()
        if serve:
            self.kb.reindex_all()

    # config efetiva ----------------------------------------------------------
    def oidc_config(self) -> OidcConfig:
        return apply_overrides(self.config.enterprise.oidc, self.estore.get_setting("oidc"))

    def sp_config(self) -> SharepointConfig:
        return apply_overrides(self.config.enterprise.sharepoint, self.estore.get_setting("sharepoint"))

    def m365_config(self) -> M365Config:
        return apply_overrides(self.config.enterprise.m365, self.estore.get_setting("m365"))

    def google_config(self) -> GoogleConfig:
        return apply_overrides(self.config.enterprise.google, self.estore.get_setting("google"))

    def credential_value(self, name: str) -> str | None:
        """Value of an ORG credential by name — internal use by the control plane
        (never returned via the API; invariant #15)."""
        for meta in self.store.list_credentials("org", ORG_OWNER):
            if meta["name"] == name:
                row = self.store.get_credential(str(meta["id"]))
                if row:
                    try:
                        return decrypt_secret(self.auth._secret, str(row["value_enc"]))
                    except Exception:
                        return None
        return None

    def secret_configured(self, name: str) -> bool:
        return any(m["name"] == name for m in self.store.list_credentials("org", ORG_OWNER))

    # grafos ----------------------------------------------------------------------
    def sharepoint_graph(self, http: httpx.AsyncClient) -> GraphClient | None:
        cfg = self.sp_config()
        secret = self.credential_value(cfg.client_secret_credential)
        if not (secret and cfg.tenant and cfg.client_id):
            return None
        return GraphClient(
            http, tenant=cfg.tenant, client_id=cfg.client_id, client_secret=secret,
            login_host=cfg.login_host, graph_base=cfg.graph_base,
        )

    def directory_graph(self, http: httpx.AsyncClient) -> GraphClient | None:
        """App-only Graph with the SAME app as the login (User.Read.All /
        GroupMember.Read.All granted by the admin)."""
        cfg = self.oidc_config()
        secret = self.credential_value(cfg.client_secret_credential)
        if not (secret and cfg.tenant and cfg.client_id):
            return None
        login_host = cfg.authority.split(f"/{cfg.tenant}")[0] if cfg.authority else "https://login.microsoftonline.com"
        return GraphClient(
            http, tenant=cfg.tenant, client_id=cfg.client_id, client_secret=secret,
            login_host=login_host, graph_base=cfg.graph_base,
        )

    # acesso ------------------------------------------------------------------------
    def access_for(self, user: dict[str, Any] | None) -> Access:
        return self.kb.access_for(user, self.sp_config().acl_max_age_hours)

    # directory job -----------------------------------------------------------------
    async def run_directory_sync(self) -> dict[str, Any]:
        """Disables accounts removed/disabled in Entra and reapplies groups."""
        if not self.estore.sync_begin("directory"):
            return {"skipped": "already running"}
        stats = {"checked": 0, "disabled": 0, "reactivated": 0, "updated": 0,
                 "errors": 0, "skipped_master": 0}
        try:
            async with self.http_factory() as http:
                graph = self.directory_graph(http)
                if graph is None:
                    raise GraphError("OIDC app has no secret configured")
                for ident in self.estore.list_identities():
                    await self._sync_one(graph, ident, stats)
            self.estore.sync_end("directory", "ok", stats=stats)
        except Exception as exc:
            self.estore.sync_end("directory", "error", str(exc), stats)
            raise
        return stats

    async def _sync_one(self, graph: GraphClient, ident: dict[str, Any], stats: dict[str, Any]) -> None:
        user_id = ident["user_id"]
        user = self.store.get_user(user_id)
        if not user:
            return
        stats["checked"] += 1
        try:
            resp = await graph.request(
                "GET", f"/users/{ident['oid']}?$select=id,accountEnabled,userPrincipalName"
            )
        except GraphError:
            stats["errors"] += 1
            return
        if resp.status_code in (401, 403):
            raise GraphError(f"Graph negou User.Read.All (HTTP {resp.status_code})", resp.status_code)
        if resp.status_code == 404:
            state = "removed"
        elif resp.status_code == 200:
            state = "active" if resp.json().get("accountEnabled", True) is not False else "disabled"
        else:
            stats["errors"] += 1  # transient: NEVER deactivates on error
            return
        if state != "active":
            self.estore.set_identity_state(user_id, state)
            if user["role"] == "master":
                stats["skipped_master"] += 1  # platform owner keeps the password: no lockout
            elif user["status"] == "active":
                self.estore.set_user_status(user_id, "disabled")
                self.store.revoke_all_sessions(user_id)  # invariante nº 10
                stats["disabled"] += 1
            return
        try:
            groups = await self.oidc.member_groups(graph, ident["oid"])
        except GraphError:
            stats["errors"] += 1
            return
        if user["status"] == "disabled" and ident["directory_state"] != "active":
            self.estore.set_user_status(user_id, "active")  # only reactivates what the job disabled
            stats["reactivated"] += 1
        self.estore.set_identity_state(user_id, "active", groups)
        self.oidc.sync_user_groups(user_id, groups)
        stats["updated"] += 1

    # agendador ----------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None:
            self._started = time.monotonic()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    def _due(self, source: str, minutes: int) -> bool:
        if minutes <= 0:
            return False
        st = self.estore.get_sync(source)
        if st["running"]:
            return False
        last = st.get("finished_at")
        if not last:
            return True
        age = _dt.datetime.now(_dt.UTC) - _dt.datetime.fromisoformat(last)
        return age >= _dt.timedelta(minutes=minutes)

    def _sharepoint_due(self) -> bool:
        sp = self.sp_config()
        booted = time.monotonic() - self._started >= SP_BOOT_DELAY_SECS
        return booted and sp.ready and self._due("sharepoint", sp.sync_minutes)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_SECS)
            try:
                if self._sharepoint_due():
                    with contextlib.suppress(Exception):
                        await self.sharepoint.run()
                oc = self.oidc_config()
                if oc.ready and self._due("directory", oc.sync_minutes):
                    with contextlib.suppress(Exception):
                        await self.run_directory_sync()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("enterprise: tick failed")

    def overview(self) -> dict[str, Any]:
        return {
            "sharepoint": self.estore.get_sync("sharepoint"),
            "directory": self.estore.get_sync("directory"),
            "docs": {"kb": self.index.count("kb"), "sp": self.index.count("sp")},
        }

