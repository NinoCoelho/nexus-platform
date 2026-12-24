# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A backup job: create once, upload to each destination, apply retention, record state."""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
from pathlib import Path
from typing import Any

from . import archive, boot, engine, retention, schedule, settings
from .destinations import Destination, LocalDestination, open_destination
from .errors import BackupError

STATE_FILE = "backup-state.json"
AUDIT_FILE = "backup-audit.jsonl"


def read_state(home: Path) -> dict[str, Any]:
    try:
        return json.loads((home / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update_state(home: Path, **changes: Any) -> None:
    state = {**read_state(home), **changes}
    tmp = home / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, home / STATE_FILE)


def audit(home: Path, actor: str, action: str, **detail: Any) -> None:
    line = {"ts": _now().isoformat(timespec="seconds"), "actor": actor, "action": action, **detail}
    fd = os.open(home / AUDIT_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def local_roots(cfg: settings.BackupSettings) -> tuple[Path, ...]:
    """Local backup folders: never archived inside a backup, never moved by a restore."""
    return tuple(
        Path(d["path"]).expanduser().resolve()
        for d in cfg.destinations
        if d.get("type") == "local" and d.get("path")
    )


def run(home: Path, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """The whole job (state, upload, retention) holds the lock a restore also takes."""
    with engine.job_lock(home):
        return _run(home, *args, **kwargs)


def _run(
    home: Path,
    actor: str,
    trigger: str,
    destinations: list[str] | None = None,
    include_models: bool | None = None,
    progress: archive.Progress | None = None,
) -> dict[str, Any]:
    cfg = settings.load(home)
    wanted = destinations or [d["id"] for d in cfg.destinations]
    specs = {d["id"]: d for d in cfg.destinations if d["id"] in wanted}
    if not specs:
        raise BackupError("no destination configured")
    update_state(home, last_attempt_at=_now().isoformat(), last_error="")
    removed: list[str] = []
    try:
        opened = {name: open_destination(spec) for name, spec in specs.items()}

        def before_upload(name: str, dest: Destination, size: int) -> None:
            if isinstance(dest, LocalDestination):
                dest.root.mkdir(parents=True, exist_ok=True)
                removed.extend(
                    retention.free_space(
                        dest,
                        specs[name].get("retention") or {},
                        cfg.instance_id,
                        int(size * 1.05),
                        shutil.disk_usage(dest.root).free,
                    )
                )

        meta = engine.create_backup(
            home,
            opened,
            actor,
            trigger,
            include_models,
            skip=local_roots(cfg),
            progress=progress,
            before_upload=before_upload,
        )
        errors = dict(meta["failed_destinations"])
        alerts = []
        for name, dest in opened.items():
            policy = specs[name].get("retention") or {}
            if name in errors or not policy:
                continue  # never delete after a failed upload
            try:
                result = retention.apply(dest, policy, cfg.instance_id)
            except (BackupError, OSError) as exc:
                alerts.append(f"{name}: retention failed: {exc}")
                continue
            for backup, reason in result["delete"]:
                audit(
                    home,
                    actor,
                    "delete",
                    backup_id=backup["backup_id"],
                    destination=name,
                    reason=reason,
                )
            if result["over_budget"]:
                alerts.append(f"{name}: protected backups alone exceed the volume limit")
    except BaseException as exc:
        update_state(home, last_error=str(exc) or type(exc).__name__)
        audit(home, actor, "backup_failed", error=str(exc))
        raise
    finally:
        for key in removed:
            audit(home, actor, "delete", key=key, reason="disk_space")
    error = "; ".join(f"{n}: {e}" for n, e in errors.items())
    changes: dict[str, Any] = {"last_error": error, "alerts": alerts, "last_backup": meta["backup_id"]}
    if not error:
        changes["last_success_at"] = _now().isoformat()
    update_state(home, **changes)
    audit(home, actor, "backup", backup_id=meta["backup_id"], size=meta["size"], error=error)
    return meta


def run_if_due(home: Path) -> dict[str, Any] | None:
    """Called by the hourly timer; the schedule itself is edited from the Admin."""
    with engine.job_lock(home):
        cfg = settings.load(home)
        update_state(home, last_tick_at=_now().isoformat())
        if boot.schedulers_paused(home):
            return None  # restore drill
        if not schedule.is_due(cfg.schedule, read_state(home), _now()):
            return None
        return run(home, "scheduler", "schedule", cfg.schedule.get("destinations") or None)
