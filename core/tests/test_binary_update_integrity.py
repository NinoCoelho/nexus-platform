# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""llama-server updater: SHA256 verification and a real download lock."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import threading

import pytest

from platform_core.local_llm import binary_update as bu


def _tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"#!/bin/sh\necho hi\n"
        ti = tarfile.TarInfo("llama-b1/llama-server")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class _Resp:
    def __init__(self, data: bytes) -> None:
        self._b = io.BytesIO(data)
        self.headers = {"content-length": str(len(data))}

    def read(self, n=-1):
        return self._b.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _install_fakes(monkeypatch, tmp_path, digest, gate=None):
    blob = _tarball()
    dist = "llama-b1-bin-linux-amd64.tar.gz"
    asset = {"name": dist}
    if digest == "good":
        asset["digest"] = "sha256:" + hashlib.sha256(blob).hexdigest()
    elif digest == "bad":
        asset["digest"] = "sha256:" + "0" * 64

    def fake_urlopen(req, timeout=0):
        url = req.full_url
        if "api.github.com" in url:
            return _Resp(json.dumps({"assets": [asset]}).encode())
        if gate is not None:
            gate.wait(5)
        return _Resp(blob)

    monkeypatch.setattr(bu, "urlopen", fake_urlopen)
    monkeypatch.setattr(bu, "_LLAMA_DIR", tmp_path / "llama")
    monkeypatch.setattr(bu, "cleanup_old", lambda keep_current="": [])
    return dist


def test_sha256_mismatch_refuses_install(monkeypatch, tmp_path):
    dist = _install_fakes(monkeypatch, tmp_path, "bad")
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        bu.download_and_install("https://x/y", "b1", dist)
    assert bu._find_server(tmp_path / "llama" / "llama-b1") is None


def test_sha256_match_installs(monkeypatch, tmp_path):
    dist = _install_fakes(monkeypatch, tmp_path, "good")
    path = bu.download_and_install("https://x/y", "b1", dist)
    assert path.name == "llama-server" and path.stat().st_mode & 0o111


def test_no_published_digest_still_installs(monkeypatch, tmp_path):
    dist = _install_fakes(monkeypatch, tmp_path, None)
    assert bu.download_and_install("https://x/y", "b1", dist).exists()


def test_download_lock_is_real(monkeypatch, tmp_path):
    gate = threading.Event()
    dist = _install_fakes(monkeypatch, tmp_path, "good", gate)
    results: list = []
    t1 = threading.Thread(target=lambda: results.append(bu.download_and_install("https://x/y", "b1", dist)))
    t1.start()
    for _ in range(100):
        if bu.is_downloading():
            break
        threading.Event().wait(0.02)
    assert bu.is_downloading()
    t2 = threading.Thread(target=lambda: results.append(bu.download_and_install("https://x/y", "b1", dist)))
    t2.start()
    threading.Event().wait(0.2)
    assert t2.is_alive()  # second caller waits instead of racing
    gate.set()
    t1.join(10)
    t2.join(10)
    assert len(results) == 2 and results[0] == results[1]
    assert not bu.is_downloading()
