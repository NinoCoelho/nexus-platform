# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``nexus-platform-backup`` — full instance backup and restore."""

from __future__ import annotations

import argparse
import datetime as _dt
import getpass
import os
import sys
from pathlib import Path
from typing import Any

from . import engine, metadata, remote, restore, retention, runner, schedule, settings, timer
from .destinations import Destination, LocalDestination, open_destination
from .errors import BackupError


def _actor() -> str:
    return f"cli:{getpass.getuser()}"


def _destination(home: Path, args: argparse.Namespace) -> Destination:
    if args.dir:
        return LocalDestination(args.dir)
    spec = settings.load(home).destination(args.dest)
    if spec is None:
        raise BackupError("no destination: use --dir or configure one")
    return open_destination(spec)


def _kit(path: str) -> metadata.RecoveryKit:
    return metadata.RecoveryKit.parse(Path(path).expanduser().read_text(encoding="utf-8"))


def _init(home: Path, args: argparse.Namespace) -> None:
    if args.local_dir:
        settings.check_local_path(home, Path(args.local_dir))
    cfg = settings.load(home)
    if cfg.age_recipient and not args.rotate:
        raise BackupError("already initialised; --rotate creates a new kit for future backups")
    cfg.instance_name = args.name or cfg.instance_name
    kit, cfg.age_recipient, cfg.signing_key = metadata.generate_keys()
    out = Path(args.kit_out).expanduser()
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never overwrite a kit
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(kit.render(cfg.instance_name, cfg.instance_id))
    if args.local_dir:
        path = str(Path(args.local_dir).expanduser().resolve())
        cfg.destinations = [d for d in cfg.destinations if d.get("id") != "local"]
        cfg.destinations.append({"id": "local", "type": "local", "path": path})
    cfg.kit_created_at = _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")
    settings.save(home, cfg)
    print(f"recovery kit written to {out}")
    print("MOVE IT OFF THIS MACHINE: without it no backup can be restored.")


def _create(home: Path, args: argparse.Namespace) -> None:
    def progress(step: str, value: int) -> None:
        print(f"  {step}: {value}", file=sys.stderr)

    include = True if args.include_models else None
    if args.dir:  # ad-hoc folder, outside the configured destinations and their retention
        root = Path(args.dir).expanduser().resolve()
        make = lambda: engine.create_backup(  # noqa: E731
            home,
            LocalDestination(str(root)),
            _actor(),
            include_models=include,
            skip=(root, *runner.local_roots(settings.load(home))),
            progress=progress,
        )
    else:
        wanted = [args.dest] if args.dest else None
        make = lambda: runner.run(home, _actor(), "manual", wanted, include, progress)  # noqa: E731
    if args.require_stopped:
        with restore.gateway_lock(home, exclusive=True):
            meta = make()
    else:
        meta = make()
    print(f"{meta['backup_id']}  {meta['size'] >> 20} MB  {meta['counts']['files']} files")
    for warning in meta["warnings"]:
        print(f"warning: {warning}")
    for name, error in meta["failed_destinations"].items():
        print(f"error: {name}: {error}", file=sys.stderr)
    if meta["failed_destinations"]:
        raise SystemExit(1)


def _run_if_due(home: Path, args: argparse.Namespace) -> None:
    meta = runner.run_if_due(home)
    print(meta["backup_id"] if meta else "not due")
    if meta and meta["failed_destinations"]:
        raise SystemExit(1)


def _destination_add(home: Path, args: argparse.Namespace) -> None:
    cfg = settings.load(home)
    spec: dict[str, Any] = {"id": args.id, "type": args.type}
    for name in ("path", "endpoint", "region", "bucket", "prefix", "host", "port", "user"):
        if getattr(args, name) not in (None, ""):
            spec[name] = getattr(args, name)
    if args.type == "local":
        spec["path"] = str(Path(args.path or "").expanduser().resolve())
        settings.check_local_path(home, Path(spec["path"]))
    if args.type == "s3":
        spec["access_key"] = args.access_key or os.environ.get("NEXUS_BACKUP_S3_ACCESS_KEY", "")
        spec["secret_key"] = os.environ.get("NEXUS_BACKUP_S3_SECRET_KEY") or getpass.getpass(
            "S3 secret key: "
        )
    if args.type == "sftp":
        spec["host_key"], fingerprint = remote.scan_host_key(args.host or "", args.port or 22)
        print(fingerprint)
        if input("Trust this host key? [y/N] ").lower() != "y":
            raise BackupError("cancelled")
        spec["private_key"], public = remote.generate_ssh_key()
        print(f"add this line to authorized_keys on the server:\n{public}")
        input("Press Enter once it is there... ")
    open_destination(spec).test()
    cfg.destinations = [d for d in cfg.destinations if d.get("id") != args.id] + [spec]
    settings.save(home, cfg)
    print(f"destination {args.id} ok")


def _retention(home: Path, args: argparse.Namespace) -> None:
    cfg = settings.load(home)
    spec = cfg.destination(args.dest)
    if spec is None:
        raise BackupError("no such destination")
    policy = dict(spec.get("retention") or {})
    for name in ("keep_last", "keep_daily", "keep_weekly", "keep_monthly", "max_age_days"):
        if getattr(args, name) is not None:
            policy[name] = getattr(args, name)
    if args.max_gb is not None:
        policy["max_bytes"] = int(args.max_gb * 1024**3)
    if args.min_copies is not None:
        policy["min_copies"] = args.min_copies
    preview = retention.plan(engine.list_backups(open_destination(spec)), policy, cfg.instance_id)
    for backup, reason in preview["delete"]:
        print(f"would delete {backup['backup_id']} ({reason})")
    if preview["over_budget"]:
        print("warning: protected backups alone exceed the volume limit")
    if args.save:
        spec["retention"] = policy
        settings.save(home, cfg)
        print("saved; applied after the next backup")


def _schedule(home: Path, args: argparse.Namespace) -> None:
    if args.action == "install":
        print(timer.install(home))
        return
    if args.action == "remove":
        print(timer.remove(home))
        return
    cfg = settings.load(home)
    current = dict(cfg.schedule)
    for name in ("frequency", "every_hours", "time", "weekday", "day", "timezone"):
        if getattr(args, name) is not None:
            current[name] = getattr(args, name)
    current["enabled"] = args.action == "on"
    cfg.schedule = schedule.validate(current)
    settings.save(home, cfg)
    print(cfg.schedule)


def _list(home: Path, args: argparse.Namespace) -> None:
    for meta in engine.list_backups(_destination(home, args)):
        code = meta.get("code") or {}
        print(
            f"{meta['backup_id']}  {meta['created_at']}  {meta['size'] >> 20} MB  "
            f"{meta['instance'].get('name')}  {code.get('tag') or code.get('commit', '')[:8]}  "
            f"{meta.get('created_by')}"
        )


def _verify(home: Path, args: argparse.Namespace) -> None:
    dest = _destination(home, args)
    meta = engine.find_backup(dest, args.backup_id)
    if args.key:
        engine.verify_full(dest, meta, _kit(args.key))
        print("ok: signature, decryption, file hashes and databases")
    else:
        engine.verify_remote(dest, meta)
        print("ok: checksum (use --key for a full verification)")


def _restore(home: Path, args: argparse.Namespace) -> None:
    dest = _destination(home, args)
    meta = engine.find_backup(dest, args.backup_id)
    kit = _kit(args.key)
    source = meta["instance"]
    print(f"backup {meta['backup_id']} of {source.get('name')} ({source.get('public_url')})")
    print(f"made {meta['created_at']} by {meta.get('created_by')}; restoring into {home}")
    if not args.yes:
        print("Two live copies of one instance duplicate schedulers, heartbeats and M365 polling.")
        if input("Is the original instance stopped? Type 'restore' to continue: ") != "restore":
            raise BackupError("cancelled")
    home.mkdir(parents=True, exist_ok=True)
    keep = runner.local_roots(settings.load(home))
    keep += (dest.root,) if isinstance(dest, LocalDestination) else ()
    with restore.gateway_lock(home, exclusive=True), engine.job_lock(home):
        restore.stage(home, dest, meta, kit)
        report = restore.apply(home, revoke_sessions=args.revoke_sessions, keep=keep)
    print(f"restored. previous content kept in {report['previous']}")
    for warning in report["warnings"]:
        print(f"warning: {warning}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nexus-platform-backup", description=__doc__)
    default_home = os.environ.get("NEXUS_PLATFORM_HOME", "~/.nexus-platform")
    parser.add_argument("--home", default=default_home, help="platform home (%(default)s)")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func: Any, help_text: str) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name, help=help_text)
        cmd.set_defaults(func=func)
        return cmd

    def with_destination(cmd: argparse.ArgumentParser) -> argparse.ArgumentParser:
        cmd.add_argument("--dest", help="configured destination id (default: the first)")
        cmd.add_argument("--dir", help="a local backup directory instead of a configured one")
        return cmd

    init = add("init", _init, "create the keys and the recovery kit")
    init.add_argument("--kit-out", required=True, help="where to write the recovery kit")
    init.add_argument("--local-dir", help="also configure a local destination")
    init.add_argument("--name", help="instance name shown in the history")
    init.add_argument("--rotate", action="store_true")

    create = with_destination(add("create", _create, "back up the running instance"))
    create.add_argument("--include-models", action="store_true")
    create.add_argument(
        "--require-stopped", action="store_true", help="cold backup: fail if the gateway is up"
    )

    with_destination(add("list", _list, "backups on a destination"))

    verify = with_destination(add("verify", _verify, "check a backup"))
    verify.add_argument("backup_id")
    verify.add_argument("--key", help="recovery kit, for a full verification")

    rest = with_destination(add("restore", _restore, "restore (gateway stopped)"))
    rest.add_argument("backup_id")
    rest.add_argument("--key", required=True, help="recovery kit")
    rest.add_argument("--revoke-sessions", action="store_true")
    rest.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    add("run-if-due", _run_if_due, "scheduled tick (used by the timer)")

    dest = add("destination", _destination_add, "add or replace a destination")
    dest.add_argument("id")
    dest.add_argument("type", choices=("local", "s3", "sftp"))
    for name in ("path", "endpoint", "region", "bucket", "prefix", "host", "user", "access-key"):
        dest.add_argument(f"--{name}")
    dest.add_argument("--port", type=int)

    keep = add("retention", _retention, "preview or save the retention of a destination")
    keep.add_argument("--dest")
    for name in ("keep-last", "keep-daily", "keep-weekly", "keep-monthly", "max-age-days"):
        keep.add_argument(f"--{name}", type=int)
    keep.add_argument("--min-copies", type=int)
    keep.add_argument("--max-gb", type=float)
    keep.add_argument("--save", action="store_true")

    plan = add("schedule", _schedule, "automatic backups")
    plan.add_argument("action", choices=("on", "off", "install", "remove"))
    plan.add_argument("--frequency", choices=schedule.FREQUENCIES)
    plan.add_argument("--every-hours", type=int)
    plan.add_argument("--time")
    plan.add_argument("--weekday", type=int)
    plan.add_argument("--day", type=int)
    plan.add_argument("--timezone")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    home = Path(args.home).expanduser().absolute()
    try:
        args.func(home, args)
    except (BackupError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
