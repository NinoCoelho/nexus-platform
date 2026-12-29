# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Offboarding + handover service (state machine and read-only source access).

Account states: ``active -> disabled -> offboarded -> deleted``. ``offboarded`` keeps
everything in place (vault, memory, history) but the account has no login, no sessions
and no worker in normal use. An admin (master) may then *grant* an active user read
access to that content; the recipient browses/searches it and *imports* copies into
their own vault under ``handover/<name>-<date>/``. Deleting the account removes the
originals and the grants; the recipients' copies stay.

Source reads are never done from disk by the gateway. They go through the offboarded
user's own worker on its Unix socket (``supervisor.ensure(..., allow_offboarded=True)``,
used ONLY here) restricted to a read-only route allowlist (:data:`READ_ROUTES`).

Dashboards on offboard: the account's published dashboards are UNPUBLISHED (retain-and-stop
would keep serving a frozen snapshot of a departed person's data, and would need a worker
for keep-alive). The slugs stay reserved and the definitions stay in the vault, so the
data is still reachable through handover; only the public/TV exposure stops.

Honesty note: not tamper-proof. ``offboard_audit`` is append-only through SQL triggers,
but whoever owns the SQLite file can still rewrite it.
"""

from __future__ import annotations

import datetime as _dt
import logging
import posixpath
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

import httpx

from .errors import ApiProblem

log = logging.getLogger(__name__)

# --- limits ------------------------------------------------------------------
PREVIEW_BYTES = 64 * 1024  # file preview prefix returned to the recipient
MAX_TEXT_BYTES = 1 * 1024 * 1024  # = vault._MAX_SIZE (PUT /vault/file)
MAX_BINARY_BYTES = 32 * 1024 * 1024  # = vault._MAX_BINARY_SIZE (/vault/upload)
MAX_IMPORT_FILES = 300  # per import operation (files + expanded folders)
MAX_IMPORT_BYTES = 64 * 1024 * 1024  # per import operation (sum of sizes)
MAX_TREE_ENTRIES = 50_000
MAX_SESSIONS_PER_IMPORT = 50
MAX_SESSION_MD_BYTES = MAX_TEXT_BYTES
_WORKER_TIMEOUT = httpx.Timeout(30.0)

# Exactly what a handover may ever ask a source worker. GET only; nothing else exists
# on SourceWorker, and anything not matching is refused before the request is built.
READ_ROUTES: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/vault/tree$"),
    re.compile(r"^/vault/file$"),
    re.compile(r"^/vault/raw$"),
    re.compile(r"^/vault/search$"),
    re.compile(r"^/sessions$"),
    re.compile(r"^/sessions/(?!\.+/)[A-Za-z0-9._-]{1,128}/export$"),
)

SESSION_ID = re.compile(r"^(?!\.+$)[A-Za-z0-9._-]{1,128}$")


# --- path policy ---------------------------------------------------------------
def _excluded_files() -> set[str]:
    from .skill_catalog import _EXCLUDED_FILES

    return {n.lower() for n in _EXCLUDED_FILES}


_BLOCKED_STEMS = {
    "credential", "credentials", "secret", "secrets", "token", "tokens",
    "password", "passwords", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
}
_BLOCKED_SUFFIXES = (
    ".sqlite", ".sqlite3", ".db", ".sqlite-wal", ".sqlite-shm", ".db-wal", ".db-shm",
    ".pem", ".key", ".p12", ".pfx", ".kdbx",
)
_BLOCKED_NAMES = {"config.toml", ".env", "credentials.json", "secrets.json", "auth.json"}


def normalize_rel(raw: Any) -> str:
    """Strict vault-relative path: no absolute, no ``..``/``.``/empty parts, no NUL/control
    chars, no backslash, no drive letters, no ``vault://``. Raises ApiProblem(400)."""
    bad = ApiProblem(400, "invalid path", code="invalid_path")
    if not isinstance(raw, str):
        raise bad
    p = raw.strip()
    if p.endswith("/"):
        p = p[:-1]
    if not p or len(p) > 1024 or "\\" in p or any(ord(c) < 32 for c in p):
        raise bad
    if p.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", p) or "://" in p:
        raise bad
    parts = p.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise bad
    if posixpath.normpath(p) != p:
        raise bad
    return p


# Vault scaffolding created for every account (not the person's knowledge): hidden at the root.
_SCAFFOLD_ROOTS = {"_system", "calendars"}


def blocked_reason(rel: str) -> str | None:
    """Why a normalized path must never be listed/read/imported (None = allowed)."""
    parts = rel.split("/")
    if parts[0].lower() in _SCAFFOLD_ROOTS:
        return "scaffolding"
    excluded = _excluded_files()
    for part in parts:
        low = part.lower()
        if part.startswith("."):  # hidden: .env*, .nexus-platform, .git, org markers...
            return "hidden"
        if low in excluded or low in _BLOCKED_NAMES or low.startswith(".env"):
            return "credential_file"
    name = parts[-1].lower()
    stem = name.rsplit(".", 1)[0] if "." in name else name
    if stem in _BLOCKED_STEMS or name.endswith(_BLOCKED_SUFFIXES):
        return "credential_file"
    return None


def vault_dir_of(user: dict[str, Any]) -> Path:
    """Where the worker keeps the vault (HOME=<home_path>; core home.py ``~/.nexus-platform/vault``)."""
    return Path(str(user["home_path"])) / ".nexus-platform" / "vault"


def has_symlink(vault_dir: Path, rel: str) -> bool:
    """Best-effort metadata check on the gateway side: any path component a symlink.
    (The worker's realpath guard already refuses escapes; this also hides the names.)
    If the vault is not reachable from here, nothing is reported."""
    cur = vault_dir
    try:
        for part in rel.split("/"):
            cur = cur / part
            if cur.is_symlink():
                return True
    except OSError:
        return False
    return False


def visible_entries(user: dict[str, Any], entries: Any) -> list[dict[str, Any]]:
    """Tree entries a recipient may see: normalized, not credential-like, no symlinks."""
    vdir = vault_dir_of(user)
    out: list[dict[str, Any]] = []
    if not isinstance(entries, list):
        return out
    for e in entries[:MAX_TREE_ENTRIES]:
        if not isinstance(e, dict):
            continue
        try:
            rel = normalize_rel(e.get("path"))
        except ApiProblem:
            continue
        if blocked_reason(rel) or has_symlink(vdir, rel):
            continue
        out.append({
            "path": rel,
            "type": "dir" if e.get("type") == "dir" else "file",
            "size": e.get("size"),
            "mtime": e.get("mtime"),
        })
    return out


def assert_allowed_path(user: dict[str, Any], raw: Any) -> str:
    rel = normalize_rel(raw)
    if blocked_reason(rel) or has_symlink(vault_dir_of(user), rel):
        raise ApiProblem(403, "path not allowed", code="path_not_allowed")
    return rel


# --- naming ----------------------------------------------------------------------
def source_name(email: str) -> str:
    local = (email or "").split("@")[0].lower()
    slug = re.sub(r"[^a-z0-9._-]+", "-", local).strip("-.")
    return slug[:40] or "user"


def import_dest_dir(email: str, today: _dt.date | None = None) -> str:
    day = (today or _dt.datetime.now(_dt.UTC).date()).isoformat()
    return f"handover/{source_name(email)}-{day}"


def unique_path(path: str, taken: set[str]) -> str:
    """Never overwrite: ``a.md`` -> ``a-2.md``, ``a-3.md``... (``taken`` is updated)."""
    cand = path
    if cand in taken:
        stem, ext = posixpath.splitext(path)
        n = 2
        while f"{stem}-{n}{ext}" in taken:
            n += 1
        cand = f"{stem}-{n}{ext}"
    taken.add(cand)
    return cand


_TEXT_EXTS = {
    ".md", ".mdx", ".txt", ".markdown", ".csv", ".json", ".yaml", ".yml", ".toml", ".xml",
    ".html", ".css", ".js", ".ts", ".py", ".rs", ".go", ".sh", ".bash", ".zsh",
}
_TYPE_ALIASES = {
    "note": {"md", "markdown", "mdx", "txt"},
    "text": {"md", "markdown", "mdx", "txt", "csv", "json", "yaml", "yml"},
    "image": {"png", "jpg", "jpeg", "gif", "webp", "svg"},
    "document": {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt"},
}


def parse_types(raw: str | None) -> set[str]:
    out: set[str] = set()
    for tok in (raw or "").split(","):
        tok = tok.strip().lower().lstrip(".")
        if tok:
            out |= _TYPE_ALIASES.get(tok, {tok})
    return out


def parse_when(raw: str | None, field: str) -> float | None:
    if not raw:
        return None
    try:
        dt = _dt.datetime.fromisoformat(raw.strip())
    except ValueError:
        raise ApiProblem(422, f"invalid {field}", code="invalid_date") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.UTC)
    return dt.timestamp()


# --- source worker (read-only) -----------------------------------------------------
class SourceWorker:
    """Read-only client over an offboarded user's worker. Only :meth:`get` / :meth:`stream_bytes`
    exist and both enforce :data:`READ_ROUTES`; the worker is touched so idle eviction
    (short for offboarded accounts) stops it afterwards."""

    def __init__(self, supervisor: Any, user_id: str) -> None:
        self._sup = supervisor
        self.user_id = user_id

    async def handle(self) -> Any:
        try:
            handle = await self._sup.ensure(self.user_id, allow_offboarded=True)
        except Exception as exc:
            log.warning("handover: source worker of %s unavailable: %s", self.user_id, exc)
            raise ApiProblem(503, "source worker unavailable", code="source_unavailable") from exc
        self._sup.touch(handle)
        return handle

    @staticmethod
    def _check(path: str) -> None:
        if not any(r.match(path) for r in READ_ROUTES):
            raise PermissionError(f"route not allowed for handover: {path}")

    async def get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        self._check(path)
        handle = await self.handle()
        try:
            return await handle.client.get(path, params=params, timeout=_WORKER_TIMEOUT)
        except httpx.HTTPError as exc:
            raise ApiProblem(502, "source worker error", code="source_unavailable") from exc

    async def read_bytes(self, path: str, params: dict[str, Any], cap: int) -> tuple[bytes, bool]:
        """First ``cap`` bytes of a GET body (streamed, never loads a huge file).
        Returns (data, truncated); 404 -> FileNotFoundError."""
        self._check(path)
        handle = await self.handle()
        buf = bytearray()
        truncated = False
        try:
            async with handle.client.stream("GET", path, params=params, timeout=_WORKER_TIMEOUT) as resp:
                if resp.status_code == 404:
                    raise FileNotFoundError(path)
                if resp.status_code != 200:
                    raise ApiProblem(502, "source worker error", code="source_unavailable")
                async for chunk in resp.aiter_bytes():
                    buf += chunk
                    if len(buf) > cap:
                        truncated = True
                        del buf[cap:]
                        break
        except httpx.HTTPError as exc:
            raise ApiProblem(502, "source worker error", code="source_unavailable") from exc
        return bytes(buf), truncated

    async def tree(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        resp = await self.get("/vault/tree")
        if resp.status_code != 200:
            raise ApiProblem(502, "source worker error", code="source_unavailable")
        return visible_entries(user, resp.json())


# --- grants / authorization ------------------------------------------------------
def active_grant(store: Any, recipient_id: str, source_id: str) -> dict[str, Any] | None:
    for g in store.list_handover_grants(
        source_user_id=source_id, recipient_user_id=recipient_id, active_only=True
    ):
        return g
    return None


def resolve_handover(platform: Any, recipient_id: str, source_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(grant, source_user) when the recipient holds an active grant on an offboarded source;
    otherwise a uniform 404 (never reveals whether the account or grant exists)."""
    nf = ApiProblem(404, "not found", code="not_found")
    store = platform.store
    grant = active_grant(store, recipient_id, source_id)
    if grant is None:
        raise nf
    source = store.get_user(source_id)
    recipient = store.get_user(recipient_id)
    if not source or source["status"] != "offboarded" or not recipient or recipient["status"] != "active":
        raise nf
    return grant, source


def audit(store: Any, **kw: Any) -> None:
    store.insert_offboard_audit(**kw)


def new_op_id() -> str:
    return uuid.uuid4().hex


def require_reason(raw: Any) -> str:
    reason = (raw or "").strip() if isinstance(raw, str) else ""
    if not reason:
        raise ApiProblem(422, "reason is required", code="reason_required")
    if len(reason) > 2000:
        raise ApiProblem(422, "reason too long", code="reason_too_long")
    return reason


# --- admin actions --------------------------------------------------------------------
async def offboard_user(platform: Any, actor: str, user_id: str, reason_raw: Any) -> dict[str, Any]:
    store = platform.store
    reason = require_reason(reason_raw)
    user = store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    if user["role"] == "master":
        raise ApiProblem(409, "the master role cannot be offboarded", code="master_role_locked")
    if user["status"] != "disabled":
        raise ApiProblem(
            409, "only a disabled account can be offboarded", code="offboard_requires_disabled",
            params={"status": user["status"]},
        )
    op_id = new_op_id()
    platform.enterprise.estore.set_user_status(user_id, "offboarded")
    platform.events.clear_user(user_id)  # queued events of an offboarded account never run
    revoked = store.revoke_all_sessions(user_id)
    # No worker may outlive the state change (a running one would keep its triggers
    # and LLM access); handover re-spawns it on demand, read-only.
    with _suppress():
        await platform.supervisor.restart(user_id, force=True)
    hub = getattr(platform, "relay_hub", None)
    if hub is not None:
        for dev in list(hub.user_devices_connected(user_id)):
            with _suppress():
                await hub.kick(dev)
    slugs = store.unpublish_owner_dashboards(user_id)
    if slugs:
        from .routes_dashboards import _notify

        for slug in slugs:
            with _suppress():
                _notify(slug, {"type": "unpublished"})
    audit(
        store, actor=actor, target_user=user_id, action="offboard", reason=reason, op_id=op_id,
        detail={"email": user["email"], "revoked_sessions": revoked, "unpublished_dashboards": slugs},
    )
    return {"id": user_id, "status": "offboarded", "revoked": revoked, "unpublished_dashboards": slugs}


def grant_handover(
    platform: Any, actor: str, source_id: str, recipient_id: Any, reason_raw: Any, include_history: bool
) -> dict[str, Any]:
    store = platform.store
    reason = require_reason(reason_raw)
    source = store.get_user(source_id)
    if source is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    if source["status"] != "offboarded":
        raise ApiProblem(409, "account is not offboarded", code="not_offboarded")
    recipient = store.get_user(str(recipient_id or ""))
    if recipient is None:
        raise ApiProblem(404, "recipient not found", code="user_not_found")
    if recipient["id"] == source_id:
        raise ApiProblem(409, "recipient cannot be the offboarded account", code="invalid_recipient")
    if recipient["status"] != "active":
        raise ApiProblem(409, "recipient must be an active user", code="recipient_inactive")
    if active_grant(store, recipient["id"], source_id):
        raise ApiProblem(409, "an active grant already exists", code="grant_exists")
    gid = uuid.uuid4().hex
    store.create_handover_grant(gid, source_id, recipient["id"], actor, reason, include_history)
    audit(
        store, actor=actor, target_user=source_id, recipient=recipient["id"],
        action="handover_grant", reason=reason, op_id=new_op_id(),
        detail={"grant_id": gid, "include_history": include_history,
                "recipient_email": recipient["email"], "source_email": source["email"]},
    )
    return store.get_handover_grant(gid) or {}


def revoke_grant(platform: Any, actor: str, grant_id: str) -> dict[str, Any]:
    store = platform.store
    grant = store.get_handover_grant(grant_id)
    if grant is None:
        raise ApiProblem(404, "grant not found", code="grant_not_found")
    changed = store.revoke_handover_grant(grant_id)
    if changed:
        audit(
            store, actor=actor, target_user=grant["source_user_id"],
            recipient=grant["recipient_user_id"], action="handover_revoke",
            op_id=new_op_id(), detail={"grant_id": grant_id},
        )
    return store.get_handover_grant(grant_id) or {}


async def delete_user(platform: Any, actor: str, user_id: str, confirm_email: Any) -> dict[str, Any]:
    """Destructive: originals disappear, recipients' copies stay.

    Audit: ``user_delete_started`` (intent) first; ``user_delete`` only once the home and the
    DB rows are gone; ``user_delete_failed`` (error class only) if anything raised."""
    store = platform.store
    user = store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    if user["role"] == "master":
        raise ApiProblem(409, "the master role cannot be deleted", code="master_role_locked")
    if user["status"] != "offboarded":
        raise ApiProblem(409, "only an offboarded account can be deleted", code="delete_requires_offboarded")
    if not isinstance(confirm_email, str) or confirm_email.strip().lower() != str(user["email"]).lower():
        raise ApiProblem(422, "confirm_email does not match the account email", code="confirm_email_mismatch")
    home = _home_to_remove(platform.config, user)
    grants = [g["id"] for g in store.list_handover_grants(source_user_id=user_id)]
    op_id = new_op_id()
    audit(
        store, actor=actor, target_user=user_id, action="user_delete_started", op_id=op_id,
        detail={"email": user["email"], "grants": grants, "home": str(home)},
    )
    try:
        await platform.supervisor.restart(user_id, force=True)
        try:
            if home.exists():
                shutil.rmtree(home)  # symlinks are removed, never followed
        except OSError as exc:
            log.error("offboarding: could not remove %s: %s", home, exc)
            raise ApiProblem(
                500, "could not remove the home directory", code="home_delete_failed"
            ) from exc
        store.delete_user_account(user_id)
        platform.events.clear_user(user_id)
    except BaseException as exc:
        # Account row stays (the home may be partially gone): the delete can be retried.
        with _suppress():
            audit(
                store, actor=actor, target_user=user_id, action="user_delete_failed", op_id=op_id,
                detail={"email": user["email"],
                        "error_class": type(exc.__cause__ or exc).__name__,
                        "code": getattr(exc, "code", None)},
            )
        raise
    audit(
        store, actor=actor, target_user=user_id, action="user_delete", op_id=op_id,
        detail={"email": user["email"], "grants": grants, "home_removed": str(home)},
    )
    return {"id": user_id, "deleted": True, "grants_removed": len(grants)}


def _home_to_remove(config: Any, user: dict[str, Any]) -> Path:
    home = Path(str(user["home_path"])).resolve()
    root = Path(config.users_dir).resolve()
    if home == root or root not in home.parents:
        raise ApiProblem(500, "home path outside the users directory", code="home_path_invalid")
    return home


class _suppress:
    """``contextlib.suppress(Exception)`` that logs (best-effort side effects)."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, et: Any, ev: Any, tb: Any) -> bool:
        if ev is not None and isinstance(ev, Exception):
            log.warning("offboarding: best-effort step failed: %s", ev)
            return True
        return False


# --- redaction -----------------------------------------------------------------------
def redact_session_markdown(platform: Any, source_id: str, text: str) -> str:
    """Core's ``redact_secrets`` (importable from the gateway venv) plus the literal values
    of the source user's entitled credentials, wherever they appear."""
    try:
        from .spawn_env import entitled_credential_values

        for value in sorted(
            (v for v in entitled_credential_values(platform.config, platform.store, source_id).values()
             if isinstance(v, str) and len(v) >= 6),
            key=len, reverse=True,
        ):
            text = text.replace(value, "[REDACTED]")
    except Exception:
        log.warning("handover: credential-literal redaction skipped", exc_info=True)
    from platform_core.agent.loop.summarize import redact_secrets

    return redact_secrets(text)


# --- import -----------------------------------------------------------------------------
async def plan_import(
    source: dict[str, Any], sw: SourceWorker, files: list[Any], folders: list[Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Expands files + folders into [{path, size}] (deduped, source order) and the skipped list."""
    tree = await sw.tree(source)
    by_path = {e["path"]: e for e in tree}
    picked: dict[str, dict[str, Any]] = {}
    skipped: list[dict[str, Any]] = []
    for raw in files:
        try:
            rel = normalize_rel(raw)
        except ApiProblem:
            skipped.append({"path": str(raw)[:200], "reason": "invalid_path"})
            continue
        ent = by_path.get(rel)
        if ent is None or ent["type"] != "file":
            skipped.append({"path": rel, "reason": "not_found" if not blocked_reason(rel) else "not_allowed"})
            continue
        picked[rel] = ent
    for raw in folders:
        try:
            rel = normalize_rel(raw)
        except ApiProblem:
            skipped.append({"path": str(raw)[:200], "reason": "invalid_path"})
            continue
        ent = by_path.get(rel)
        if ent is None or ent["type"] != "dir":
            skipped.append({"path": rel, "reason": "not_found" if not blocked_reason(rel) else "not_allowed"})
            continue
        for p, e in by_path.items():
            if e["type"] == "file" and p.startswith(rel + "/"):
                picked[p] = e
    return list(picked.values()), skipped


def enforce_caps(items: list[dict[str, Any]], extra_files: int = 0, extra_bytes: int = 0) -> int:
    total = sum(int(e.get("size") or 0) for e in items) + extra_bytes
    if len(items) + extra_files > MAX_IMPORT_FILES or total > MAX_IMPORT_BYTES:
        raise ApiProblem(
            413, "import too large for one operation", code="import_too_large",
            params={"files": len(items) + extra_files, "bytes": total,
                    "max_files": MAX_IMPORT_FILES, "max_bytes": MAX_IMPORT_BYTES},
        )
    return total


def is_text(rel: str, data: bytes) -> bool:
    if posixpath.splitext(rel.lower())[1] not in _TEXT_EXTS:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


async def recipient_taken(handle: Any) -> set[str]:
    resp = await handle.client.get("/vault/tree", timeout=_WORKER_TIMEOUT)
    if resp.status_code != 200:
        raise ApiProblem(502, "recipient worker error", code="recipient_unavailable")
    return {str(e.get("path")) for e in resp.json() if isinstance(e, dict)}


async def write_to_recipient(handle: Any, dest: str, data: bytes) -> str | None:
    """Writes through the recipient's own worker routes so indexing/history hooks run.
    Returns an error reason or None."""
    try:
        if is_text(dest, data) and len(data) <= MAX_TEXT_BYTES:
            resp = await handle.client.put(
                "/vault/file", json={"path": dest, "content": data.decode("utf-8")},
                timeout=_WORKER_TIMEOUT,
            )
            return None if resp.status_code in (200, 204) else f"rejected_{resp.status_code}"
        if posixpath.splitext(dest.lower())[1] in _TEXT_EXTS:
            return "too_large"  # a text extension is stored as text by /vault/upload: 1 MiB cap
        folder, leaf = posixpath.split(dest)
        resp = await handle.client.post(
            "/vault/upload", data={"path": folder}, files={"file": (leaf, data)},
            timeout=httpx.Timeout(120.0),
        )
        return None if resp.status_code == 200 else f"rejected_{resp.status_code}"
    except httpx.HTTPError:
        return "recipient_unreachable"


def binary_safe_leaf(rel: str) -> str:
    """/vault/upload rewrites the file name (``[^\\w.\\-]+`` -> ``_``): pre-apply it so the
    path we dedupe and report is the path that really gets written."""
    folder, leaf = posixpath.split(rel)
    if posixpath.splitext(leaf.lower())[1] in _TEXT_EXTS:
        return rel
    leaf = re.sub(r"[^\w.\-]+", "_", leaf)
    return posixpath.join(folder, leaf) if folder else leaf
