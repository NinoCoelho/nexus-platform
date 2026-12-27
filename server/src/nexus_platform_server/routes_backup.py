# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Backup/restore from the web.

``/admin/backup/*`` is master-only. ``/auth/restore/*`` offers the same restore to a
brand-new installation and closes as soon as any account exists. Destination secrets are
write-only and the recovery kit is only held in memory.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as _dt
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import Principal
from .backup import boot, engine, metadata, remote, restore, retention, runner, schedule, settings
from .backup.destinations import Destination, LocalDestination, open_destination
from .backup.errors import BackupError
from .errors import ApiProblem

admin_router = APIRouter(prefix="/admin/backup")
setup_router = APIRouter(prefix="/auth/restore")

_SECRET_FIELDS = ("secret_key", "private_key")
_SPEC_FIELDS = (
    "path",
    "endpoint",
    "region",
    "bucket",
    "prefix",
    "access_key",
    "secret_key",
    "host",
    "port",
    "user",
    "host_key",
    "private_key",
    "public_key",
    "retention",
)
_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_BACKUP_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{6}")


class DestinationPayload(BaseModel):
    type: str
    path: str = ""
    endpoint: str = ""
    region: str = ""
    bucket: str = ""
    prefix: str = ""
    access_key: str = ""
    secret_key: str = ""
    host: str = ""
    port: int = 22
    user: str = ""
    host_key: str = ""
    private_key: str = ""
    public_key: str = ""
    retention: dict[str, int] = Field(default_factory=dict)


class HostPayload(BaseModel):
    host: str
    port: int = 22


class KitPayload(BaseModel):
    password: str
    rotate: bool = False


class RunPayload(BaseModel):
    destinations: list[str] = Field(default_factory=list)
    include_models: bool | None = None


class GeneralPayload(BaseModel):
    instance_name: str = Field(min_length=1, max_length=60)
    include_models: bool = False


class PinPayload(BaseModel):
    pinned: bool


class PasswordPayload(BaseModel):
    password: str


class StagePayload(BaseModel):
    destination: str = ""  # configured id, or "" when `spec`/`upload` is used
    spec: DestinationPayload | None = None
    upload: str = ""
    backup_id: str
    kit: str


class ApplyPayload(BaseModel):
    password: str = ""
    confirm_name: str
    revoke_sessions: bool = True
    pause_schedulers: bool = False


# --- helpers ------------------------------------------------------------------


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _setup_open(request: Request) -> None:
    platform = request.app.state.platform
    if platform.store.count_users() > 0:
        raise ApiProblem(403, "setup is closed", code="bootstrap_closed")


def _home(request: Request) -> Path:
    return Path(request.app.state.platform.config.data_dir).expanduser().resolve()


def _email(request: Request, principal: Principal) -> str:
    user = request.app.state.platform.store.get_user(principal.user_id)
    return str(user["email"]) if user else principal.user_id


def _problem(exc: Exception) -> ApiProblem:
    return ApiProblem(400, str(exc), code="backup_error")


@contextlib.contextmanager
def _errors():
    try:
        yield
    except (BackupError, OSError, ValueError) as exc:
        raise _problem(exc) from exc


def _public(spec: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in spec.items() if k not in _SECRET_FIELDS}
    out.update({f"has_{k}": bool(spec.get(k)) for k in _SECRET_FIELDS})
    return out


def _build_spec(
    dest_id: str, payload: DestinationPayload, previous: dict[str, Any] | None
) -> dict[str, Any]:
    spec: dict[str, Any] = {"id": dest_id, "type": payload.type}
    for name in _SPEC_FIELDS:
        value = getattr(payload, name)
        if value not in ("", {}):
            spec[name] = value
    # secrets left blank keep the stored value, but never follow a changed endpoint
    same_target = previous and all(
        previous.get(k, "") == spec.get(k, "")
        for k in ("type", "endpoint", "bucket", "host", "user")
    )
    if same_target:
        # a pasted private key makes the stored public line stale
        keep = _SECRET_FIELDS if payload.private_key else (*_SECRET_FIELDS, "public_key")
        for name in keep:
            if not spec.get(name) and previous.get(name):
                spec[name] = previous[name]
    if payload.type != "sftp":
        spec.pop("port", None)
    elif not spec.get("private_key"):
        spec["private_key"], spec["public_key"] = remote.generate_ssh_key()
    return spec


def _configured(request: Request, dest_id: str) -> tuple[settings.BackupSettings, dict[str, Any]]:
    cfg = settings.load(_home(request))
    spec = cfg.destination(dest_id)
    if spec is None:
        raise ApiProblem(404, "destination not found", code="destination_not_found")
    return cfg, spec


def _open(request: Request, dest_id: str) -> Destination:
    _cfg, spec = _configured(request, dest_id)
    with _errors():
        return open_destination(spec)


def _meta(dest: Destination, backup_id: str) -> dict[str, Any]:
    with _errors():
        return engine.find_backup(dest, backup_id)


def _history(dest: Destination) -> list[dict[str, Any]]:
    with _errors():
        return engine.list_backups(dest)


def _save(request: Request, cfg: settings.BackupSettings) -> None:
    settings.save(_home(request), cfg)


def _start(request: Request, kind: str, work) -> dict[str, Any]:
    with _errors():
        return request.app.state.backup_jobs.start(kind, work)


# --- settings -----------------------------------------------------------------


@admin_router.get("")
def overview(request: Request) -> dict[str, Any]:
    _master(request)
    home = _home(request)
    cfg = settings.load(home)
    if not (home / settings.FILE_NAME).exists():
        settings.save(home, cfg)  # fixes the instance id on first view
    state = runner.read_state(home)
    now = _dt.datetime.now(_dt.UTC)
    upcoming = schedule.next_run(cfg.schedule, state, now)
    tick = state.get("last_tick_at")
    return {
        "instance_id": cfg.instance_id,
        "instance_name": cfg.instance_name,
        "include_models": cfg.include_models,
        "kit_created_at": cfg.kit_created_at,
        "destinations": [_public(d) for d in cfg.destinations],
        "schedule": cfg.schedule,
        "state": state,
        "next_run_at": upcoming.isoformat() if upcoming else None,
        "stale": schedule.is_stale(cfg.schedule, state, now),
        # no tick for over two hours: the system timer is not installed or not running
        "timer_active": bool(
            tick and now - _dt.datetime.fromisoformat(tick) < _dt.timedelta(hours=2)
        ),
        "schedulers_paused": boot.schedulers_paused(home),
        "last_restore": boot.read_report(home),
    }


@admin_router.put("/general")
def save_general(payload: GeneralPayload, request: Request) -> dict[str, bool]:
    principal = _master(request)
    cfg = settings.load(_home(request))
    cfg.instance_name, cfg.include_models = payload.instance_name, payload.include_models
    _save(request, cfg)
    runner.audit(_home(request), _email(request, principal), "settings")
    return {"ok": True}


@admin_router.put("/destinations/{dest_id}")
def save_destination(
    dest_id: str, payload: DestinationPayload, request: Request
) -> dict[str, Any]:
    principal = _master(request)
    if not _ID.fullmatch(dest_id):
        raise ApiProblem(400, "invalid destination id", code="invalid_id")
    cfg = settings.load(_home(request))
    with _errors():
        spec = _build_spec(dest_id, payload, cfg.destination(dest_id))
        if payload.type == "local":
            settings.check_local_path(_home(request), Path(payload.path))
    cfg.destinations = [d for d in cfg.destinations if d.get("id") != dest_id] + [spec]
    _save(request, cfg)
    runner.audit(_home(request), _email(request, principal), "destination_saved", id=dest_id)
    return _public(spec)


@admin_router.delete("/destinations/{dest_id}")
def delete_destination(dest_id: str, request: Request) -> dict[str, bool]:
    principal = _master(request)
    cfg, _spec = _configured(request, dest_id)
    cfg.destinations = [d for d in cfg.destinations if d.get("id") != dest_id]
    _save(request, cfg)
    runner.audit(_home(request), _email(request, principal), "destination_removed", id=dest_id)
    return {"ok": True}


@admin_router.post("/destinations/{dest_id}/test")
def test_destination(dest_id: str, request: Request) -> dict[str, bool]:
    _master(request)
    dest = _open(request, dest_id)
    with _errors():
        dest.test()
    return {"ok": True}


@admin_router.post("/host-key")
def host_key(payload: HostPayload, request: Request) -> dict[str, str]:
    _master(request)
    with _errors():
        lines, fingerprint = remote.scan_host_key(payload.host, payload.port)
    return {"host_key": lines, "fingerprint": fingerprint}


@admin_router.post("/kit")
def create_kit(payload: KitPayload, request: Request) -> dict[str, str]:
    principal = _master(request)
    _confirm_password(request, principal, payload.password)
    cfg = settings.load(_home(request))
    if cfg.age_recipient and not payload.rotate:
        raise ApiProblem(409, "a recovery kit already exists", code="kit_exists")
    kit, cfg.age_recipient, cfg.signing_key = metadata.generate_keys()
    cfg.kit_created_at = _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")
    _save(request, cfg)
    runner.audit(_home(request), _email(request, principal), "kit_created")
    return {
        "filename": f"nexus-recovery-kit-{cfg.instance_id}.txt",
        "kit": kit.render(cfg.instance_name, cfg.instance_id),
    }


@admin_router.put("/schedule")
def save_schedule(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    principal = _master(request)
    cfg = settings.load(_home(request))
    with _errors():
        cfg.schedule = schedule.validate(payload)
    _save(request, cfg)
    runner.audit(_home(request), _email(request, principal), "schedule_saved")
    return cfg.schedule


@admin_router.post("/schedulers/resume")
def resume_schedulers(request: Request) -> dict[str, bool]:
    """After a restore drill: lifts the pause (workers pick it up on their next spawn)."""
    _master(request)
    (_home(request) / boot.PAUSE_FILE).unlink(missing_ok=True)
    return {"ok": True}


# --- jobs and history ---------------------------------------------------------


@admin_router.get("/job")
def job_status(request: Request) -> dict[str, Any]:
    _master(request)
    return request.app.state.backup_jobs.status()


@admin_router.post("/run")
def run_now(payload: RunPayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    home, actor = _home(request), _email(request, principal)
    with _errors():
        engine.require_keys(settings.load(home))

    def work(progress):
        meta = runner.run(
            home, actor, "manual", payload.destinations or None, payload.include_models, progress
        )
        return {
            "backup_id": meta["backup_id"],
            "size": meta["size"],
            "warnings": meta["warnings"],
            "failed_destinations": meta["failed_destinations"],
        }

    return _start(request, "backup", work)


@admin_router.get("/destinations/{dest_id}/backups")
def history(dest_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    cfg, spec = _configured(request, dest_id)
    backups = _history(_open(request, dest_id))
    own = [b for b in backups if b["key"].startswith(cfg.instance_id + "/")]
    preview = retention.plan(backups, spec.get("retention") or {}, cfg.instance_id)
    return {
        "backups": backups,
        "used_bytes": sum(b["size_on_destination"] for b in own),
        "estimated_next_bytes": own[0]["size_on_destination"] if own else None,
        "max_bytes": (spec.get("retention") or {}).get("max_bytes"),
        "would_delete": [
            {"backup_id": b["backup_id"], "reason": r} for b, r in preview["delete"]
        ],
    }


@admin_router.post("/destinations/{dest_id}/retention-preview")
def retention_preview(
    dest_id: str, policy: dict[str, int], request: Request
) -> dict[str, Any]:
    _master(request)
    cfg, _spec = _configured(request, dest_id)
    result = retention.plan(_history(_open(request, dest_id)), policy, cfg.instance_id)
    return {
        "delete": [
            {"backup_id": b["backup_id"], "created_at": b["created_at"], "reason": r}
            for b, r in result["delete"]
        ],
        "used_bytes": result["used_bytes"],
        "over_budget": result["over_budget"],
    }


@admin_router.post("/destinations/{dest_id}/backups/{backup_id}/verify")
def verify(dest_id: str, backup_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    dest = _open(request, dest_id)
    meta = _meta(dest, backup_id)

    def work(_progress):
        engine.verify_remote(dest, meta)
        return {"backup_id": backup_id}

    return _start(request, "verify", work)


@admin_router.put("/destinations/{dest_id}/backups/{backup_id}/pin")
def pin(dest_id: str, backup_id: str, payload: PinPayload, request: Request) -> dict[str, bool]:
    _master(request)
    dest = _open(request, dest_id)
    meta = _meta(dest, backup_id)
    with _errors():
        engine.set_marker(dest, meta["key"], engine.PIN_SUFFIX, payload.pinned)
    return {"ok": True}


@admin_router.post("/destinations/{dest_id}/backups/{backup_id}/delete")
def delete_backup(
    dest_id: str, backup_id: str, payload: PasswordPayload, request: Request
) -> dict[str, bool]:
    principal = _master(request)
    _confirm_password(request, principal, payload.password)
    dest = _open(request, dest_id)
    meta = _meta(dest, backup_id)
    with _errors():
        retention.remove(dest, meta["key"])
    runner.audit(
        _home(request),
        _email(request, principal),
        "delete",
        backup_id=backup_id,
        destination=dest_id,
        reason="manual",
    )
    return {"ok": True}


@admin_router.post("/destinations/{dest_id}/backups/{backup_id}/download")
def download(
    dest_id: str,
    backup_id: str,
    payload: PasswordPayload,
    request: Request,
    tasks: BackgroundTasks,
) -> FileResponse:
    principal = _master(request)
    _confirm_password(request, principal, payload.password)
    dest = _open(request, dest_id)
    meta = _meta(dest, backup_id)
    folder = _home(request) / "run" / "downloads" / uuid.uuid4().hex
    folder.mkdir(parents=True, mode=0o700)
    tasks.add_task(shutil.rmtree, folder, True)
    name = backup_id + engine.ARCHIVE_SUFFIX
    with _errors():
        dest.fetch(meta["key"] + engine.ARCHIVE_SUFFIX, folder / name)
    runner.audit(_home(request), _email(request, principal), "download", backup_id=backup_id)
    return FileResponse(folder / name, filename=name, media_type="application/octet-stream")


@admin_router.get("/destinations/{dest_id}/backups/{backup_id}/meta")
def download_meta(dest_id: str, backup_id: str, request: Request) -> dict[str, Any]:
    """The sidecar, needed together with the archive to restore from an upload."""
    _master(request)
    meta = _meta(_open(request, dest_id), backup_id)
    return {k: v for k, v in meta.items() if k not in engine._LISTING_FIELDS}


def _confirm_password(request: Request, principal: Principal, password: str) -> None:
    platform = request.app.state.platform
    if platform.config.standalone:
        return  # the local account has no password anyone knows; the app opened the session
    platform.auth.reauthenticate(principal.user_id, password)


# --- restore (shared by the Admin and the new-installation wizard) -----------


def _uploads(request: Request, token: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ApiProblem(400, "invalid upload", code="invalid_upload")
    return _home(request) / "run" / "uploads" / token


async def _receive(request: Request, archive_file: UploadFile, meta_file: UploadFile) -> dict:
    raw = await meta_file.read(1024 * 1024)
    try:
        import json

        meta = json.loads(raw)
        backup_id, instance_id = str(meta["backup_id"]), str(meta["instance"]["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ApiProblem(400, "invalid metadata file", code="invalid_upload") from exc
    if not _BACKUP_ID.fullmatch(backup_id) or not _ID.fullmatch(instance_id):
        raise ApiProblem(400, "invalid metadata file", code="invalid_upload")
    token = uuid.uuid4().hex
    root = _home(request) / "run" / "uploads"
    shutil.rmtree(root, ignore_errors=True)  # one upload at a time
    folder = root / token / instance_id
    folder.mkdir(parents=True, mode=0o700)
    (folder / (backup_id + engine.META_SUFFIX)).write_bytes(raw)
    with (folder / (backup_id + engine.ARCHIVE_SUFFIX)).open("wb") as out:
        await asyncio.to_thread(shutil.copyfileobj, archive_file.file, out, 1024 * 1024)
    return {"upload": token, "backup_id": backup_id}


def _source(request: Request, payload: StagePayload, setup: bool) -> Destination:
    if payload.upload:
        return LocalDestination(str(_uploads(request, payload.upload)))
    if payload.spec is not None:
        with _errors():
            return open_destination(_build_spec("restore", payload.spec, None))
    if setup:
        raise ApiProblem(400, "no source given", code="backup_error")
    return _open(request, payload.destination)


def _stage(request: Request, payload: StagePayload, setup: bool) -> dict[str, Any]:
    home = _home(request)
    dest = _source(request, payload, setup)
    with _errors():
        kit = metadata.RecoveryKit.parse(payload.kit)
    meta = _meta(dest, payload.backup_id)
    if request.app.state.platform.config.standalone and meta.get("counts", {}).get("users") != 1:
        # it would not start afterwards (standalone.ensure_local_user)
        raise ApiProblem(400, "backup of a multi-user server", code="restore_multi_user")
    public_url = request.app.state.platform.config.public_url or ""

    def work(progress):
        progress("verifying", 0)
        with engine.job_lock(home):
            plan = restore.stage(home, dest, meta, kit)
        source = meta["instance"]
        return {
            "backup": meta,
            "warnings": plan["manifest"].get("warnings", []),
            "differences": {
                "home": [source.get("home"), str(home)],
                "public_url": [source.get("public_url"), public_url],
                "os": source.get("os"),
            },
        }

    return _start(request, "restore-check", work)


def _apply(request: Request, payload: ApplyPayload, actor: str, tasks: BackgroundTasks) -> None:
    home = _home(request)
    job = request.app.state.backup_jobs.status()
    if job.get("kind") != "restore-check" or job.get("state") != "done":
        raise ApiProblem(409, "check the backup first", code="restore_not_checked")
    source = job["result"]["backup"]["instance"]
    if payload.confirm_name != source.get("name"):
        raise ApiProblem(400, "instance name does not match", code="confirm_mismatch")
    keep = [str(p) for p in runner.local_roots(settings.load(home))]
    with _errors():
        boot.request_apply(
            home,
            {
                "revoke_sessions": payload.revoke_sessions,
                "pause_schedulers": payload.pause_schedulers,
                "keep": keep,
            },
        )
    runner.audit(home, actor, "restore", backup_id=job["result"]["backup"]["backup_id"])
    # from here on nothing may touch the data that is about to be swapped
    request.app.state.platform.supervisor.closing = True
    request.app.state.restarting = True
    tasks.add_task(_restart, request.app)


async def _restart(app: Any) -> None:
    await asyncio.sleep(1)  # let the response reach the browser
    platform = app.state.platform
    with contextlib.suppress(Exception):
        await platform.supervisor.shutdown()
    if platform.terminal_sandbox is not None:
        with contextlib.suppress(Exception):
            await platform.terminal_sandbox.shutdown()
    app.state.home_lock.__exit__(None, None, None)  # the new process swaps the home
    boot.reexec()


@admin_router.post("/upload")
async def upload(
    request: Request, archive: UploadFile = File(...), meta: UploadFile = File(...)
) -> dict[str, str]:
    _master(request)
    return await _receive(request, archive, meta)


@admin_router.post("/restore/check")
def check_restore(payload: StagePayload, request: Request) -> dict[str, Any]:
    _master(request)
    return _stage(request, payload, setup=False)


@admin_router.post("/restore/apply")
def apply_restore(
    payload: ApplyPayload, request: Request, tasks: BackgroundTasks
) -> dict[str, bool]:
    principal = _master(request)
    _confirm_password(request, principal, payload.password)
    _apply(request, payload, _email(request, principal), tasks)
    return {"restarting": True}


@setup_router.get("/report")
def setup_report(request: Request) -> dict[str, Any]:
    """Why a restore on a new installation was rolled back (there is no account to log in)."""
    _setup_open(request)
    report = boot.read_report(_home(request)) or {}
    return {"ok": report.get("ok"), "error": report.get("error", "")}


@setup_router.post("/upload")
async def setup_upload(
    request: Request, archive: UploadFile = File(...), meta: UploadFile = File(...)
) -> dict[str, str]:
    _setup_open(request)
    return await _receive(request, archive, meta)


@setup_router.post("/ssh-key")
def setup_ssh_key(request: Request) -> dict[str, str]:
    _setup_open(request)
    private, public = remote.generate_ssh_key()
    return {"private_key": private, "public_key": public}


@setup_router.post("/host-key")
def setup_host_key(payload: HostPayload, request: Request) -> dict[str, str]:
    _setup_open(request)
    with _errors():
        lines, fingerprint = remote.scan_host_key(payload.host, payload.port)
    return {"host_key": lines, "fingerprint": fingerprint}


@setup_router.post("/backups")
def setup_backups(payload: DestinationPayload, request: Request) -> list[dict[str, Any]]:
    _setup_open(request)
    with _errors():
        return engine.list_backups(open_destination(_build_spec("restore", payload, None)))


@setup_router.post("/check")
def setup_check(payload: StagePayload, request: Request) -> dict[str, Any]:
    _setup_open(request)
    return _stage(request, payload, setup=True)


@setup_router.get("/job")
def setup_job(request: Request) -> dict[str, Any]:
    _setup_open(request)
    return request.app.state.backup_jobs.status()


@setup_router.post("/apply")
def setup_apply(
    payload: ApplyPayload, request: Request, tasks: BackgroundTasks
) -> dict[str, bool]:
    _setup_open(request)
    _apply(request, payload, "setup", tasks)
    return {"restarting": True}
