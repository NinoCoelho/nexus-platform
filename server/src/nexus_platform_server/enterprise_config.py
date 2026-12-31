# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Enterprise configuration (Phase 5): [auth.oidc], [sharepoint], [kb].

Two layers, like the rest of the platform: `platform.toml` is the base (bootstrap
per deploy) and the Admin can override NON-secret fields via the UI (table
`enterprise_settings`). Secrets never live here — only the NAME of the org
credential that holds them (§7.1, write-only).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from typing import Any

LOGIN_HOST = "https://login.microsoftonline.com"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"


def _str_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [v for v in value.replace(";", ",").split(",")]
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(v).strip() for v in value if str(v).strip())


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    try:
        return max(lo, min(hi, int(value)))
    except ValueError:
        return default


@dataclass(frozen=True)
class OidcConfig:
    """[auth.oidc] — "Entrar com Microsoft" login (augments the password)."""

    enabled: bool = False
    tenant: str = ""  # GUID or directory domain (never "common")
    client_id: str = ""
    client_secret_credential: str = "entra-client-secret"  # NAME of the org credential
    redirect_uri: str = ""  # empty = <gateway base>/auth/oidc/callback
    allowed_domains: tuple[str, ...] = ()  # empty = nobody (fails closed)
    auto_provision: bool = False  # JIT: cria a conta no 1º login
    link_existing: bool = True  # links the local account with the same email
    link_master: bool = False  # link master accounts? (default: no)
    label: str = "Entrar com Microsoft"
    authority: str = ""  # override (nuvens soberanas/testes)
    graph_base: str = GRAPH_BASE
    sync_minutes: int = 0  # directory job (0 = disabled)

    @property
    def authority_url(self) -> str:
        return (self.authority or f"{LOGIN_HOST}/{self.tenant}/v2.0").rstrip("/")

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.tenant and self.client_id)

    @classmethod
    def from_raw(cls, raw: Any) -> "OidcConfig":
        if not isinstance(raw, dict):
            return cls()
        d = cls()
        return cls(
            enabled=raw.get("enabled", d.enabled) is True,
            tenant=str(raw.get("tenant", "") or "").strip(),
            client_id=str(raw.get("client_id", "") or "").strip(),
            client_secret_credential=str(
                raw.get("client_secret_credential") or d.client_secret_credential
            ).strip(),
            redirect_uri=str(raw.get("redirect_uri", "") or "").strip(),
            allowed_domains=tuple(x.lower().lstrip("@") for x in _str_tuple(raw.get("allowed_domains"))),
            auto_provision=raw.get("auto_provision", False) is True,
            link_existing=raw.get("link_existing", True) is not False,
            link_master=raw.get("link_master", False) is True,
            label=str(raw.get("label") or d.label).strip()[:60],
            authority=str(raw.get("authority", "") or "").strip(),
            graph_base=str(raw.get("graph_base") or GRAPH_BASE).rstrip("/"),
            sync_minutes=_int(raw.get("sync_minutes"), 0, 0, 1440),
        )


@dataclass(frozen=True)
class SharepointConfig:
    """[sharepoint] — app-only Microsoft Graph connector (RAG with ACL)."""

    enabled: bool = False
    tenant: str = ""
    client_id: str = ""
    client_secret_credential: str = "sharepoint-client-secret"
    sites: tuple[str, ...] = ()  # "contoso.sharepoint.com:/sites/rh"
    libraries: tuple[str, ...] = ()  # names; empty = all libraries of the site
    # per-site choice made in the wizard: ((site, (drive_id, ...)), ...); a site
    # without an entry indexes all its libraries (subject to ``libraries``)
    site_libraries: tuple[tuple[str, tuple[str, ...]], ...] = ()
    sync_minutes: int = 60  # 0 = manual only
    acl_refresh_minutes: int = 60  # re-read of the ACLs (delta does not cover permissions)
    acl_max_age_hours: int = 48  # ACL older than this = invisible (0 = no expiry)
    max_file_mb: int = 25
    login_host: str = LOGIN_HOST
    graph_base: str = GRAPH_BASE

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.tenant and self.client_id and self.sites)

    def wants_drive(self, site: str, drive_id: str, name: str) -> bool:
        """Is this library part of the saved selection?"""
        if site not in self.sites:
            return False
        chosen = dict(self.site_libraries).get(site)
        if chosen:
            return drive_id in chosen
        wanted = {n.lower() for n in self.libraries}
        return not wanted or name.lower() in wanted

    @classmethod
    def from_raw(cls, raw: Any) -> "SharepointConfig":
        if not isinstance(raw, dict):
            return cls()
        d = cls()
        return cls(
            enabled=raw.get("enabled", False) is True,
            tenant=str(raw.get("tenant", "") or "").strip(),
            client_id=str(raw.get("client_id", "") or "").strip(),
            client_secret_credential=str(
                raw.get("client_secret_credential") or d.client_secret_credential
            ).strip(),
            sites=_str_tuple(raw.get("sites")),
            libraries=_str_tuple(raw.get("libraries")),
            site_libraries=tuple(
                (str(site), _str_tuple(ids))
                for site, ids in (raw.get("site_libraries") or {}).items()
                if _str_tuple(ids)
            ) if isinstance(raw.get("site_libraries"), dict) else (),
            sync_minutes=_int(raw.get("sync_minutes"), d.sync_minutes, 0, 10080),
            acl_refresh_minutes=_int(raw.get("acl_refresh_minutes"), d.acl_refresh_minutes, 1, 10080),
            acl_max_age_hours=_int(raw.get("acl_max_age_hours"), d.acl_max_age_hours, 0, 8760),
            max_file_mb=_int(raw.get("max_file_mb"), d.max_file_mb, 1, 200),
            login_host=str(raw.get("login_host") or LOGIN_HOST).rstrip("/"),
            graph_base=str(raw.get("graph_base") or GRAPH_BASE).rstrip("/"),
        )


@dataclass(frozen=True)
class M365Config:
    """[m365] — per-user (delegated) Microsoft 365 connector: mail, calendar, SharePoint.

    The refresh tokens live encrypted on the gateway; the worker never sees them.
    ``allow_write`` also requests the *ReadWrite/Send scopes (every write is still
    approved by the human in the worker).
    """

    enabled: bool = False
    tenant: str = ""
    client_id: str = ""
    client_secret_credential: str = "m365-client-secret"  # NAME of the org credential
    redirect_uri: str = ""  # empty = <gateway base>/m365/callback
    allow_write: bool = False
    max_attachment_mb: int = 10
    poll_interval_s: int = 300  # workflow triggers (mail.received / calendar.upcoming)
    login_host: str = LOGIN_HOST
    graph_base: str = GRAPH_BASE
    packs: tuple[str, ...] = ()  # optional feature packs the admin turned on (see PACKS)

    READ_SCOPES = (
        "offline_access", "User.Read", "Mail.Read", "Calendars.Read",
        "Files.Read.All", "Sites.Read.All",
    )
    WRITE_SCOPES = ("Mail.ReadWrite", "Mail.Send", "Calendars.ReadWrite", "Files.ReadWrite.All")
    # pack -> (read scopes, write scopes). Some of these need TENANT-ADMIN consent in Entra
    # (marked *): a scope the tenant has not consented makes the whole user login fail, so a
    # pack is opt-in and its scopes are requested only while it is on.
    PACKS = {
        # * ChannelMessage.Read.All needs admin consent
        "teams": (
            ("Chat.Read", "ChannelMessage.Read.All", "Team.ReadBasic.All", "Channel.ReadBasic.All"),
            ("ChatMessage.Send", "ChannelMessage.Send", "Chat.Create"),
        ),
        # SharePoint Lists: reading needs no new scope (Sites.Read.All is already requested)
        "lists": ((), ("Sites.ReadWrite.All",)),
        # To Do + Planner; User.ReadBasic.All: assignees by e-mail and their names
        "tasks": (("Tasks.Read", "User.ReadBasic.All"), ("Tasks.ReadWrite",)),
        # find meeting times / free-busy of colleagues, name -> e-mail lookup
        "people": (("People.Read", "User.ReadBasic.All", "Calendars.Read.Shared"), ()),
        # * OnlineMeetingTranscript.Read.All needs admin consent
        "meetings": (("OnlineMeetings.Read", "OnlineMeetingTranscript.Read.All"), ()),
        "mailbox": (("MailboxSettings.Read",), ("MailboxSettings.ReadWrite",)),  # auto-reply
        # the `mailbox` parameter of mail ops and triggers: what the user may open there is
        # still decided by Exchange (Full Access; Send As / Send on Behalf to send)
        "shared_mail": (("Mail.Read.Shared",), ("Mail.ReadWrite.Shared", "Mail.Send.Shared")),
    }

    @property
    def active_packs(self) -> tuple[str, ...]:
        return tuple(p for p in self.packs if p in self.PACKS)

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.tenant and self.client_id)

    @property
    def scopes(self) -> tuple[str, ...]:
        read, write = list(self.READ_SCOPES), list(self.WRITE_SCOPES if self.allow_write else ())
        for pack in self.active_packs:
            read += self.PACKS[pack][0]
            if self.allow_write:
                write += self.PACKS[pack][1]
        return tuple(dict.fromkeys(read + write))  # two packs may ask for the same scope

    @classmethod
    def from_raw(cls, raw: Any) -> "M365Config":
        if not isinstance(raw, dict):
            return cls()
        d = cls()
        return cls(
            enabled=raw.get("enabled", False) is True,
            tenant=str(raw.get("tenant", "") or "").strip(),
            client_id=str(raw.get("client_id", "") or "").strip(),
            client_secret_credential=str(
                raw.get("client_secret_credential") or d.client_secret_credential
            ).strip(),
            redirect_uri=str(raw.get("redirect_uri", "") or "").strip(),
            allow_write=raw.get("allow_write", False) is True,
            max_attachment_mb=_int(raw.get("max_attachment_mb"), d.max_attachment_mb, 1, 100),
            poll_interval_s=_int(raw.get("poll_interval_s"), d.poll_interval_s, 60, 3600),
            login_host=str(raw.get("login_host") or LOGIN_HOST).rstrip("/"),
            graph_base=str(raw.get("graph_base") or GRAPH_BASE).rstrip("/"),
            packs=tuple(dict.fromkeys(
                str(p) for p in (raw.get("packs") if isinstance(raw.get("packs"), (list, tuple)) else [])
                if str(p) in cls.PACKS
            )),
        )


_G = "https://www.googleapis.com/auth/"


@dataclass(frozen=True)
class GoogleConfig:
    """[google] — per-user (delegated) Google connector: Gmail, Calendar, Drive, Sheets.

    A user may connect several Google accounts. Refresh tokens live encrypted on the
    gateway; the worker never sees them. ``allow_write`` swaps the read-only scopes for the
    read/write ones (every write is still approved by the human in the worker).
    """

    enabled: bool = False
    client_id: str = ""
    client_secret_credential: str = "google-client-secret"  # NAME of the org credential
    redirect_uri: str = ""  # empty = <gateway base>/google/callback
    allow_write: bool = False
    max_attachment_mb: int = 10
    poll_interval_s: int = 300  # workflow triggers
    max_accounts_per_user: int = 5
    packs: tuple[str, ...] = ()  # optional feature packs the admin turned on (see PACKS)
    auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url: str = "https://oauth2.googleapis.com/token"
    revoke_url: str = "https://oauth2.googleapis.com/revoke"
    userinfo_url: str = "https://openidconnect.googleapis.com/v1/userinfo"

    IDENTITY_SCOPES = ("openid", "email", "profile")
    # The Drive scopes also authorise the Sheets API: no separate spreadsheets scope.
    READ_SCOPES = (f"{_G}gmail.readonly", f"{_G}calendar.readonly", f"{_G}drive.readonly")
    # gmail.modify and drive include their read-only versions; calendar.events does not cover
    # the calendar list and free/busy, so calendar.readonly stays.
    WRITE_SCOPES = (f"{_G}gmail.modify", f"{_G}calendar.readonly", f"{_G}calendar.events", f"{_G}drive")
    PACKS = {  # pack -> (scopes when read-only, scopes when writes are allowed)
        "tasks": ((f"{_G}tasks.readonly",), (f"{_G}tasks",)),
        "people": (
            (f"{_G}contacts.readonly", f"{_G}contacts.other.readonly", f"{_G}directory.readonly"),
            (f"{_G}contacts.readonly", f"{_G}contacts.other.readonly", f"{_G}directory.readonly"),
        ),
        # Google Workspace accounts only
        "chat": (
            (f"{_G}chat.spaces.readonly", f"{_G}chat.messages.readonly", f"{_G}chat.memberships.readonly"),
            (f"{_G}chat.spaces.readonly", f"{_G}chat.messages.readonly", f"{_G}chat.memberships.readonly",
             f"{_G}chat.messages.create"),
        ),
    }

    @property
    def active_packs(self) -> tuple[str, ...]:
        return tuple(p for p in self.packs if p in self.PACKS)

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.client_id)

    @property
    def api_scopes(self) -> tuple[str, ...]:
        """What the current configuration needs, without the identity scopes."""
        out = list(self.WRITE_SCOPES if self.allow_write else self.READ_SCOPES)
        for pack in self.active_packs:
            out += self.PACKS[pack][1 if self.allow_write else 0]
        return tuple(out)

    @property
    def scopes(self) -> tuple[str, ...]:
        return self.IDENTITY_SCOPES + self.api_scopes

    @classmethod
    def from_raw(cls, raw: Any) -> "GoogleConfig":
        if not isinstance(raw, dict):
            return cls()
        d = cls()
        packs = raw.get("packs")
        return cls(
            enabled=raw.get("enabled", False) is True,
            client_id=str(raw.get("client_id", "") or "").strip(),
            client_secret_credential=str(
                raw.get("client_secret_credential") or d.client_secret_credential
            ).strip(),
            redirect_uri=str(raw.get("redirect_uri", "") or "").strip(),
            allow_write=raw.get("allow_write", False) is True,
            max_attachment_mb=_int(raw.get("max_attachment_mb"), d.max_attachment_mb, 1, 100),
            poll_interval_s=_int(raw.get("poll_interval_s"), d.poll_interval_s, 60, 3600),
            max_accounts_per_user=_int(raw.get("max_accounts_per_user"), d.max_accounts_per_user, 1, 20),
            packs=tuple(dict.fromkeys(
                str(p) for p in (packs if isinstance(packs, (list, tuple)) else []) if str(p) in cls.PACKS
            )),
            auth_url=str(raw.get("auth_url") or d.auth_url),
            token_url=str(raw.get("token_url") or d.token_url),
            revoke_url=str(raw.get("revoke_url") or d.revoke_url),
            userinfo_url=str(raw.get("userinfo_url") or d.userinfo_url),
        )


@dataclass(frozen=True)
class KbConfig:
    """[kb] — global Knowledge Base."""

    enabled: bool = True
    max_doc_kb: int = 512

    @classmethod
    def from_raw(cls, raw: Any) -> "KbConfig":
        if not isinstance(raw, dict):
            return cls()
        return cls(
            enabled=raw.get("enabled", True) is not False,
            max_doc_kb=_int(raw.get("max_doc_kb"), 512, 8, 8192),
        )


@dataclass(frozen=True)
class EnterpriseConfig:
    oidc: OidcConfig = field(default_factory=OidcConfig)
    sharepoint: SharepointConfig = field(default_factory=SharepointConfig)
    kb: KbConfig = field(default_factory=KbConfig)
    m365: M365Config = field(default_factory=M365Config)
    google: GoogleConfig = field(default_factory=GoogleConfig)

    @classmethod
    def from_toml(cls, raw: dict[str, Any]) -> "EnterpriseConfig":
        auth = raw.get("auth", {})
        return cls(
            oidc=OidcConfig.from_raw(auth.get("oidc") if isinstance(auth, dict) else None),
            sharepoint=SharepointConfig.from_raw(raw.get("sharepoint")),
            kb=KbConfig.from_raw(raw.get("kb")),
            m365=M365Config.from_raw(raw.get("m365")),
            google=GoogleConfig.from_raw(raw.get("google")),
        )


def apply_overrides(base: Any, overrides: dict[str, Any] | None) -> Any:
    """Effective config = toml base + Admin overrides (known fields).

    Rebuilds via `from_raw` to inherit the same normalization/tolerance.
    """
    if not overrides:
        return base
    merged = {f.name: getattr(base, f.name) for f in fields(base)}
    for key, val in overrides.items():
        if key in merged:
            merged[key] = val
    out = type(base).from_raw(merged)
    return replace(out) if out is not None else base
