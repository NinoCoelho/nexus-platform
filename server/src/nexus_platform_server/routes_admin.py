# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin — backoffice (master only): invites, plans, users, sessions,
devices, usage, quota reset and worker status."""

from __future__ import annotations

import datetime as _dt
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import __version__ as _PKG_VERSION
from .auth import Principal
from .errors import ApiProblem
from .release_notes import group_subjects, version_key
from .routes_groups import GroupPayload as PlanPayload  # compat: plans = groups
from .routes_groups import create_group, list_groups, user_row
from .security import gen_token, sha256_hex


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


# Router-level guard: a handler that forgets `_master()` is still master-only.
router = APIRouter(prefix="/admin", dependencies=[Depends(_master)])


class InvitePayload(BaseModel):
    email: str
    plan_id: str | None = None
    ttl_hours: int = Field(default=168, gt=0, le=24 * 30)


@router.post("/plans")
def create_plan(payload: PlanPayload, request: Request) -> dict[str, Any]:
    """Compat: "plans" became groups — same implementation as /admin/groups."""
    return create_group(payload, request)


@router.get("/plans")
def list_plans(request: Request) -> list[dict[str, Any]]:
    return list_groups(request)


@router.post("/invites")
def create_invite(payload: InvitePayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    store = request.app.state.platform.store
    if payload.plan_id and not store.get_plan(payload.plan_id):
        raise ApiProblem(404, "plan not found", code="plan_not_found")
    token = gen_token(24)
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(hours=payload.ttl_hours)
    ).isoformat()
    store.create_invite(token, payload.email, payload.plan_id, expires_at, principal.user_id)
    base = str(request.base_url)
    return {
        "token": token,
        "email": payload.email,
        "expires_at": expires_at,
        "link": f"{base}accept?token={token}",
    }


@router.get("/invites")
def list_invites(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_invites()


@router.get("/users")
def list_users(request: Request) -> list[dict[str, Any]]:
    _master(request)
    store = request.app.state.platform.store
    # Quota/skills belong to the GROUP — the row carries the resolved association
    # (group_id/group_name) e nenhum knob individual.
    return [user_row(store, u) for u in store.list_users()]


@router.post("/users/{user_id}/revoke-sessions")
def revoke_user_sessions(user_id: str, request: Request) -> dict[str, Any]:
    """Revokes all of the user's active sessions (quick action from the row /
    user dialog in the UI)."""
    _master(request)
    store = request.app.state.platform.store
    if store.get_user(user_id) is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    return {"revoked": store.revoke_all_sessions(user_id)}


class ResetPayload(BaseModel):
    ttl_hours: int = Field(default=1, gt=0, le=72)


@router.post("/users/{user_id}/password-reset")
def create_password_reset(
    user_id: str, request: Request, payload: ResetPayload | None = None
) -> dict[str, Any]:
    """Generates a single-use link for the user to set a new password (no email
    is sent: the master passes the link on). Only the token hash stays in the DB."""
    principal = _master(request)
    store = request.app.state.platform.store
    user = store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    ttl = (payload or ResetPayload()).ttl_hours
    token = gen_token(24)
    expires_at = (_dt.datetime.now(_dt.UTC) + _dt.timedelta(hours=ttl)).isoformat()
    store.create_password_reset(sha256_hex(token), user_id, expires_at, principal.user_id)
    return {
        "email": user["email"],
        "expires_at": expires_at,
        "link": f"{request.base_url}?reset={token}",
    }


@router.get("/sessions")
def list_sessions(request: Request, user_id: str | None = None) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_sessions(user_id)


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    ok = request.app.state.platform.store.revoke_session(session_id)
    return {"revoked": ok}


class DevicePayload(BaseModel):
    name: str
    kind: str = Field(default="satellite", pattern="^(satellite|extension|infra)$")


class CredentialPayload(BaseModel):
    domain: str
    username: str
    password: str
    scope: str = Field(default="user", pattern="^(user|org)$")


@router.get("/devices")
def list_devices(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_devices()


@router.put("/credentials")
def put_credential(payload: CredentialPayload, request: Request) -> dict[str, Any]:
    """User scope (from the master) or org — resolved server-side at redeem
    (§7: org credentials never leak to the client outside the ticket)."""
    principal = _master(request)
    platform = request.app.state.platform
    from .security import fernet_for

    f = fernet_for(platform.auth.jwt_secret)
    owner = "__org__" if payload.scope == "org" else principal.user_id
    platform.store.upsert_site_credential(
        cred_id=f"cred-{uuid.uuid4().hex[:10]}",
        user_id=owner,
        domain=payload.domain.strip().lower(),
        username=payload.username,
        password_enc=f.encrypt(payload.password.encode("utf-8")).decode("utf-8"),
    )
    return {
        "domain": payload.domain.strip().lower(),
        "username": payload.username,
        "scope": payload.scope,
    }


@router.get("/credentials")
def list_credentials(request: Request) -> list[dict[str, Any]]:
    principal = _master(request)
    rows = request.app.state.platform.store.list_site_credentials(principal.user_id)
    org = request.app.state.platform.store.list_site_credentials("__org__")
    return rows + [{**r, "scope": "org"} for r in org]


class OrgSkillPayload(BaseModel):
    name: str = Field(pattern="^[a-z0-9][a-z0-9-]*$")
    description: str = ""
    content: str = ""


ORG_SKILL_TEMPLATE = """---
name: {name}
description: {description}
---

{content}
"""


@router.post("/skills/org")
def promote_org_skill(payload: OrgSkillPayload, request: Request) -> dict[str, Any]:
    """Promotes a skill to org (§7): creates/updates in the gateway's
    org directory; users receive it via grant + sync at worker spawn."""
    _master(request)
    platform = request.app.state.platform
    org_dir = platform.config.data_dir / "org-skills" / payload.name
    org_dir.mkdir(parents=True, exist_ok=True)  # promote §7
    content = payload.content or f"# {payload.name}\n\n{payload.description}\n"
    (org_dir / "SKILL.md").write_text(
        ORG_SKILL_TEMPLATE.format(
            name=payload.name, description=payload.description, content=content
        ),
        encoding="utf-8",
    )
    return {"name": payload.name, "path": str(org_dir)}


@router.get("/skills/org")
def list_org_skills(request: Request) -> list[dict[str, Any]]:
    _master(request)
    platform = request.app.state.platform
    org_dir = platform.config.data_dir / "org-skills"
    if not org_dir.exists():
        return []
    out = []
    for d in sorted(org_dir.iterdir()):
        if not d.is_dir():
            continue
        skill_md = d / "SKILL.md"
        desc = ""
        if skill_md.exists():
            for line in skill_md.read_text(encoding="utf-8").splitlines():  # noqa: E501
                if line.startswith("description:"):
                    desc = line[len("description:"):].strip()
                    break
        out.append({"name": d.name, "description": desc})
    return out


@router.delete("/skills/org/{name}")
def demote_org_skill(name: str, request: Request) -> dict[str, Any]:
    _master(request)
    import shutil

    platform = request.app.state.platform
    org_dir = platform.config.data_dir / "org-skills" / name
    if org_dir.exists():
        shutil.rmtree(org_dir)
    return {"removed": name}


@router.post("/skills/org/{name}/grant/{user_id}")
def grant_org_skill(name: str, user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    request.app.state.platform.store.grant_skill(user_id, name)
    return {"granted": name, "user_id": user_id}


@router.delete("/skills/org/{name}/grant/{user_id}")
def revoke_org_skill(name: str, user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    request.app.state.platform.store.revoke_skill(user_id, name)
    return {"revoked": name, "user_id": user_id}


@router.post("/devices")
def create_device(payload: DevicePayload, request: Request) -> dict[str, Any]:
    """Mint of a device token — the value appears ONCE (hash in the DB)."""
    principal = _master(request)
    store = request.app.state.platform.store
    device_id = f"dev-{uuid.uuid4().hex[:10]}"
    token = gen_token(24)
    store.create_device(
        device_id=device_id,
        user_id=principal.user_id,
        name=payload.name,
        kind=payload.kind,
        token_hash=sha256_hex(token),
    )
    return {
        "device_id": device_id,
        "name": payload.name,
        "kind": payload.kind,
        "token": token,
        "note": "store it now — the token is not shown again",
    }


@router.delete("/devices/{device_id}")
def revoke_device(device_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    ok = request.app.state.platform.store.revoke_device(device_id)
    return {"revoked": ok}


@router.get("/usage")
def usage(
    request: Request,
    user_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    """Aggregate per user; start/end (ISO) crop the window — the user
    dialog asks for the current month."""
    _master(request)
    return request.app.state.platform.store.usage_summary(
        user_id, start_iso=start, end_iso=end
    )


@router.post("/users/{user_id}/quota-reset")
def admin_quota_reset(user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    from .quota import QuotaResetDenied

    platform = request.app.state.platform
    try:
        return platform.quota.reset(user_id, actor="admin")
    except QuotaResetDenied as exc:
        raise ApiProblem(
            409, f"quota reset denied: {exc.reason}", code=f"quota_reset_{exc.reason}"
        ) from exc


@router.get("/workers")
def workers(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.supervisor.status()  # type: ignore[return-value]


@router.post("/workers/{user_id}/restart")
async def restart_worker(user_id: str, request: Request, force: bool = False) -> dict[str, str]:
    """Stops the user's worker; comes back up on next use.

    409 ``worker_busy`` if a turn is in progress (use ``?force=true`` to
    stop anyway).
    """
    _master(request)
    result = await request.app.state.platform.supervisor.restart(user_id, force=force)
    if result == "busy":
        raise ApiProblem(409, "worker is busy with a running turn", code="worker_busy")
    return {"status": result}


# --- auto-update: version polling (plan-auto-update) ------------------------
# Releases are TAGS (`v*`, created by .github/workflows/release.yml) and
# scripts/server-update.sh deploys the newest one — every host follows tags, so the
# version indicator compares against the newest tag too (never origin/main).

_REMOTE_TTL = 60.0  # s — don't hit the remote on every poll
_remote_cache: tuple[float, str | None] = (0.0, None)  # (checked_at, newest tag)


def _checkout_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / ".git").exists():
            return parent
    return None


def _git(root: Path, *args: str, timeout: int = 15) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _current_version() -> str | None:
    """Tag of the running checkout when HEAD is exactly a release tag, else its
    SHA; falls back to `.deployed-version` (deploy artifacts have no .git) and
    then to the package version."""
    root = _checkout_root()
    if root is not None:
        tag = _git(root, "describe", "--tags", "--exact-match", "--match", "v*", "HEAD")
        if tag is not None and tag.returncode == 0 and tag.stdout.strip():
            return tag.stdout.strip()
        out = _git(root, "rev-parse", "HEAD")
        if out is not None and out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    for base in (root, Path(__file__).resolve().parent):
        if base is None:
            continue
        marker = base / ".deployed-version"
        if marker.is_file() and marker.read_text(encoding="utf-8").strip():
            return marker.read_text(encoding="utf-8").strip()
    return _PKG_VERSION


def _latest_version() -> str | None:
    """Newest `v*` tag on origin (fetched, so it is also available locally for
    the downgrade check), cached in memory (TTL 60s)."""
    global _remote_cache
    root = _checkout_root()
    if root is None:
        return None
    checked_at, cached = _remote_cache
    if cached is not None and time.monotonic() - checked_at < _REMOTE_TTL:
        return cached
    fetched = _git(root, "fetch", "--tags", "--force", "--quiet", "origin")
    if fetched is None:
        return cached  # offline: keep the last known answer, if any
    out = _git(root, "tag", "--list", "v*", "--sort=-v:refname")
    tag = None
    if out is not None and out.returncode == 0:
        tag = next((t for t in out.stdout.split() if t), None)
    if tag is not None:
        _remote_cache = (time.monotonic(), tag)
    return tag or cached


def _is_downgrade(latest: str) -> bool:
    """True when the checkout already contains everything `latest` was cut from
    (the release commit's parent is an ancestor of HEAD) — server-update.sh
    refuses to deploy it, so it must not be offered as an update."""
    root = _checkout_root()
    if root is None:
        return False
    parent = _git(root, "rev-parse", "--verify", "--quiet", f"{latest}^{{commit}}^")
    if parent is None or parent.returncode != 0 or not parent.stdout.strip():
        return False
    anc = _git(root, "merge-base", "--is-ancestor", parent.stdout.strip(), "HEAD")
    return anc is not None and anc.returncode == 0


_NOTES_MAX_RELEASES = 20
_NOTES_MAX_COMMITS = 200


def _short_commit(ref: str | None) -> str | None:
    """Short commit hash of a tag or SHA; None without git or for unknown refs."""
    root = _checkout_root()
    if root is None or not ref:
        return None
    out = _git(root, "rev-parse", "--short", "--verify", "--quiet", f"{ref}^{{commit}}")
    if out is None or out.returncode != 0:
        return None
    return out.stdout.strip() or None


def _release_tags() -> list[str]:
    """Local `v*` tags, oldest first."""
    root = _checkout_root()
    if root is None:
        return []
    out = _git(root, "tag", "--list", "v*")
    if out is None or out.returncode != 0:
        return []
    return sorted(out.stdout.split(), key=version_key)


def _release_entry(tag: str, base: str | None) -> dict[str, Any]:
    """Notes of `tag`: the commits it has that `base` (previous release) lacks."""
    root = _checkout_root()
    assert root is not None  # only called with tags read from the checkout
    date = _git(root, "log", "-1", "--format=%cI", f"{tag}^{{commit}}")
    log = _git(
        root, "log", "--no-merges", "--format=%s", f"--max-count={_NOTES_MAX_COMMITS}",
        f"{base}..{tag}" if base else tag,
    )
    return {
        "version": tag,
        "commit": _short_commit(tag),
        "date": date.stdout.strip() if date is not None and date.returncode == 0 else None,
        **group_subjects(log.stdout.splitlines() if log is not None and log.returncode == 0 else []),
    }


def _release_notes(current: str | None) -> list[dict[str, Any]]:
    """Releases still to be applied on top of `current`, newest first; when there
    are none, the notes of the running release itself."""
    tags = _release_tags()
    if not tags or not current:
        return []
    # `.deployed-version` records the tag without the "v"
    running = next((t for t in (current, f"v{current}") if t in tags), None)
    if running is not None:
        pos = tags.index(running)
        pending = [(t, tags[i - 1]) for i, t in enumerate(tags) if i > pos]
        if not pending:
            pending = [(running, tags[pos - 1] if pos else None)]
    else:
        # untagged checkout (a SHA): pending = releases it does not contain yet
        newer = [t for t in tags if not _is_downgrade(t)]
        pending = list(zip(newer, [current, *newer[:-1]]))
    return [_release_entry(t, base) for t, base in reversed(pending[-_NOTES_MAX_RELEASES:])]


@router.get("/version")
def version(request: Request) -> dict[str, Any]:
    """Running version vs the newest release tag — polled by the master shell;
    `updating` reflects the flag set by POST /admin/update."""
    _master(request)
    current = _current_version()
    latest = _latest_version()
    return {
        "current": current,
        "latest": latest,
        "current_commit": _short_commit(current) or _short_commit(current and f"v{current}"),
        "latest_commit": _short_commit(latest),
        "update_available": bool(
            current and latest and current != latest and not _is_downgrade(latest)
        ),
        "updating": getattr(request.app.state, "update_in_progress", False),
    }


@router.get("/release-notes")
def release_notes(request: Request) -> dict[str, Any]:
    """Changes of each release pending on this host (or of the running one)."""
    _master(request)
    _latest_version()  # fetches the tags
    return {"releases": _release_notes(_current_version())}


@router.post("/update")
def trigger_update(request: Request) -> dict[str, Any]:
    """Runs the configured update command in the background (deploys are
    async — the server restarts, so the response returns before it).
    409 ``update_in_progress`` while one is already running."""
    _master(request)
    state = request.app.state
    if getattr(state, "update_in_progress", False):
        raise ApiProblem(409, "update already in progress", code="update_in_progress")
    platform = state.platform
    cmd = shlex.split(platform.config.update_command)
    if not cmd:
        raise ApiProblem(400, "no update command configured", code="update_not_configured")
    log_path = platform.config.data_dir / "update.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("ab") as log:
            proc = subprocess.Popen(
                cmd,
                cwd=platform.config.checkout_dir,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except OSError as exc:
        raise ApiProblem(500, f"failed to start update: {exc}", code="update_start_failed") from exc
    state.update_in_progress = True
    state.update_proc = proc

    def _clear_flag() -> None:
        # A successful deploy restarts the process (flag dies with it); a
        # failed/rolled-back one just ends — release the lock so retry works.
        proc.wait()
        if getattr(state, "update_proc", None) is proc:
            state.update_in_progress = False

    threading.Thread(target=_clear_flag, name="nxp-update-watch", daemon=True).start()
    return {
        "status": "started",
        "command": platform.config.update_command,
        "log": str(log_path),
    }
