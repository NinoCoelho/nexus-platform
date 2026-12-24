# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Off-host destinations: S3-compatible buckets and SSH/SFTP with public-key auth."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .archive import sha256_file
from .destinations import Destination
from .errors import BackupError


class S3Destination(Destination):
    def __init__(self, spec: dict[str, Any]) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = str(spec.get("bucket", ""))
        if not self.bucket:
            raise BackupError("S3 destination needs a bucket")
        prefix = str(spec.get("prefix", "")).strip("/")
        self.prefix = prefix + "/" if prefix else ""
        endpoint = str(spec.get("endpoint", "")) or None
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=str(spec.get("region", "")) or None,
            aws_access_key_id=spec.get("access_key") or None,
            aws_secret_access_key=spec.get("secret_key") or None,
            config=Config(
                # many S3-compatible providers reject the newer default checksums
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                s3={"addressing_style": "path"} if endpoint else {},
                retries={"max_attempts": 5, "mode": "standard"},
            ),
        )

    @contextlib.contextmanager
    def _errors(self) -> Iterator[None]:
        from boto3.exceptions import Boto3Error
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            yield
        except (Boto3Error, BotoCoreError, ClientError) as exc:
            raise BackupError(f"S3: {exc}") from exc

    def put(self, source: Path, key: str) -> None:
        with self._errors():
            self.client.upload_file(str(source), self.bucket, self.prefix + key)

    def fetch(self, key: str, target: Path) -> None:
        with self._errors():
            self.client.download_file(self.bucket, self.prefix + key, str(target))

    def list(self) -> dict[str, int]:
        found: dict[str, int] = {}
        with self._errors():
            pages = self.client.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=self.prefix
            )
            for page in pages:
                for item in page.get("Contents", []):
                    key = item["Key"][len(self.prefix) :]
                    if key.count("/") == 1:
                        found[key] = int(item["Size"])
        return found

    def delete(self, key: str) -> None:
        with self._errors():
            self.client.delete_object(Bucket=self.bucket, Key=self.prefix + key)

    def read(self, key: str) -> bytes:
        with self._errors():
            return self.client.get_object(Bucket=self.bucket, Key=self.prefix + key)["Body"].read()

    def sha256(self, key: str) -> str:
        digest = hashlib.sha256()
        with self._errors():
            body = self.client.get_object(Bucket=self.bucket, Key=self.prefix + key)["Body"]
            while chunk := body.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()


def generate_ssh_key() -> tuple[str, str]:
    """``(private OpenSSH PEM, public line)`` for ``authorized_keys``."""
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    ).decode()
    public = key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )
    return private, public.decode() + " nexus-backup"


_HOST = re.compile(r"[A-Za-z0-9._:\[\]-]+")
_USER = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._-]*")


def _check_target(host: str, port: int) -> None:
    if not _HOST.fullmatch(host) or host.startswith("-") or not 0 < port < 65536:
        raise BackupError("invalid SSH host or port")


def scan_host_key(host: str, port: int = 22) -> tuple[str, str]:
    """``(known_hosts lines, fingerprint)`` for the operator to confirm once."""
    _check_target(host, port)
    try:
        scan = subprocess.run(
            ["ssh-keyscan", "-T", "10", "-p", str(port), "-t", "ed25519,ecdsa,rsa", host],
            capture_output=True,
            text=True,
            timeout=30,
        )
        lines = "\n".join(x for x in scan.stdout.splitlines() if x and not x.startswith("#"))
        if not lines:
            raise BackupError(f"no SSH host key from {host}:{port}")
        fingerprints = subprocess.run(
            ["ssh-keygen", "-lf", "-"], input=lines, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupError(f"ssh-keyscan failed: {exc}") from exc
    return lines, fingerprints.stdout.strip()


def _quote(path: str) -> str:
    if any(c in path for c in '"\\\n\r*?['):
        raise BackupError(f"unsupported character in SFTP path: {path!r}")
    return f'"{path}"'


class SftpDestination(Destination):
    """Uses the system ``sftp`` binary: key auth only, pinned host key."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.host = str(spec.get("host", ""))
        self.port = int(spec.get("port") or 22)
        self.user = str(spec.get("user", ""))
        self.root = str(spec.get("path", "")).rstrip("/") or "nexus-backups"
        self.private_key = str(spec.get("private_key", ""))
        self.host_key = str(spec.get("host_key", ""))
        _check_target(self.host, self.port)
        if not _USER.fullmatch(self.user):
            raise BackupError("invalid SSH user")
        if self.root.startswith("-"):
            raise BackupError("invalid SFTP path")
        if not self.private_key or not self.host_key:
            raise BackupError("SFTP needs a private key and a confirmed host key")

    def _run(self, commands: list[str]) -> str:
        with tempfile.TemporaryDirectory(prefix="nexus-sftp-") as tmp:
            key, known = Path(tmp) / "key", Path(tmp) / "known_hosts"
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(self.private_key.rstrip("\n") + "\n")
            known.write_text(self.host_key.rstrip("\n") + "\n")
            options = [
                "BatchMode=yes",
                "StrictHostKeyChecking=yes",
                "IdentitiesOnly=yes",
                f"UserKnownHostsFile={known}",
                "ConnectTimeout=20",
                "ServerAliveInterval=30",
            ]
            argv = ["sftp", "-q", "-F", "/dev/null", "-i", str(key), "-P", str(self.port)]
            for option in options:
                argv += ["-o", option]
            argv += ["-b", "-", f"{self.user}@{self.host}"]
            try:
                done = subprocess.run(
                    argv,
                    input="\n".join(commands) + "\n",
                    capture_output=True,
                    text=True,
                    timeout=6 * 3600,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise BackupError(f"SFTP failed: {exc}") from exc
        if done.returncode != 0:
            raise BackupError(f"SFTP failed: {done.stderr.strip()[-400:]}")
        return done.stdout

    def _remote(self, key: str) -> str:
        parts = PurePosixPath(key).parts
        if ".." in parts or PurePosixPath(key).is_absolute():
            raise BackupError(f"invalid key: {key}")
        return f"{self.root}/{key}"

    def put(self, source: Path, key: str) -> None:
        target = self._remote(key)
        parent = str(PurePosixPath(target).parent)
        # "-" prefix: ignore "already exists"
        made = ["/".join(parent.split("/")[: i + 1]) for i in range(len(parent.split("/")))]
        commands = [f"-mkdir {_quote(d)}" for d in made if d]
        commands += [
            f"put {_quote(str(source))} {_quote(target + '.partial')}",
            f"-rm {_quote(target)}",
            f"rename {_quote(target + '.partial')} {_quote(target)}",
        ]
        self._run(commands)

    def fetch(self, key: str, target: Path) -> None:
        self._run([f"get {_quote(self._remote(key))} {_quote(str(target))}"])

    def _entries(self, directory: str) -> list[tuple[str, int, bool]]:
        out = self._run([f"-ls -ln {_quote(directory)}"])
        entries = []
        for line in out.splitlines():
            fields = line.split(maxsplit=8)
            if len(fields) == 9 and fields[0][0] in "-d" and fields[4].isdigit():
                name = fields[8].rstrip("/").rsplit("/", 1)[-1]
                if name not in (".", ".."):
                    entries.append((name, int(fields[4]), fields[0][0] == "d"))
        return entries

    def list(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for name, _size, is_dir in self._entries(self.root):
            if not is_dir:
                continue
            for child, size, child_is_dir in self._entries(f"{self.root}/{name}"):
                if not child_is_dir and not child.endswith(".partial"):
                    found[f"{name}/{child}"] = size
        return found

    def delete(self, key: str) -> None:
        self._run([f"-rm {_quote(self._remote(key))}"])

    def read(self, key: str) -> bytes:
        with tempfile.TemporaryDirectory(prefix="nexus-sftp-") as tmp:
            local = Path(tmp) / "object"
            self.fetch(key, local)
            return local.read_bytes()

    def sha256(self, key: str) -> str:
        with tempfile.TemporaryDirectory(prefix="nexus-sftp-") as tmp:
            local = Path(tmp) / "object"
            self.fetch(key, local)
            return sha256_file(local)
