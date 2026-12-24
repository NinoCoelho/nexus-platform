# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Installs the hourly tick that runs ``run-if-due``."""

from __future__ import annotations

import os
import pwd
import subprocess
import sys
from pathlib import Path

from .errors import BackupError


def _name(home: Path) -> str:
    slug = "".join(c if c.isalnum() else "-" for c in str(home)).strip("-")
    return f"nexus-backup-{slug}"[:200]


def command(home: Path) -> str:
    return f'"{sys.executable}" -m nexus_platform_server.backup.cli --home "{home}" run-if-due'


def units(home: Path, user: str | None) -> dict[str, str]:
    run_as = f"User={user}\n" if user else ""
    env_file = home / "secrets.env"
    return {
        ".service": (
            "[Unit]\nDescription=Nexus backup (scheduled)\n\n[Service]\nType=oneshot\n"
            f"{run_as}EnvironmentFile=-{env_file}\nExecStart={command(home)}\n"
        ),
        ".timer": (
            "[Unit]\nDescription=Nexus backup hourly tick\n\n[Timer]\nOnCalendar=hourly\n"
            "Persistent=true\nRandomizedDelaySec=120\n\n[Install]\nWantedBy=timers.target\n"
        ),
    }


def _layout() -> tuple[Path, list[str]]:
    if os.geteuid() == 0:
        return Path("/etc/systemd/system"), ["systemctl"]
    return Path.home() / ".config" / "systemd" / "user", ["systemctl", "--user"]


def install(home: Path) -> str:
    if not sys.platform.startswith("linux"):
        return f"no systemd here; add this to `crontab -e`:\n7 * * * * {command(home)}"
    directory, systemctl = _layout()
    directory.mkdir(parents=True, exist_ok=True)
    # as root the job still runs as the owner of the instance
    user = pwd.getpwuid(home.stat().st_uid).pw_name if os.geteuid() == 0 else None
    name = _name(home)
    for suffix, text in units(home, user).items():
        (directory / (name + suffix)).write_text(text, encoding="utf-8")
    try:
        subprocess.run([*systemctl, "daemon-reload"], check=True)
        subprocess.run([*systemctl, "enable", "--now", name + ".timer"], check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupError(f"could not enable the timer: {exc}") from exc
    hint = "" if user else "\nfor a user without a login session: loginctl enable-linger"
    return f"timer {name}.timer enabled{hint}"


def remove(home: Path) -> str:
    if not sys.platform.startswith("linux"):
        return "remove the crontab line by hand"
    directory, systemctl = _layout()
    name = _name(home)
    subprocess.run([*systemctl, "disable", "--now", name + ".timer"], check=False)
    for suffix in (".service", ".timer"):
        (directory / (name + suffix)).unlink(missing_ok=True)
    subprocess.run([*systemctl, "daemon-reload"], check=False)
    return "timer removed"
