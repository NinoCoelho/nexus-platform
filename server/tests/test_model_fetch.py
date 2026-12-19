# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Verified download of the spawn-router (fake local HTTP server, no network)."""

from __future__ import annotations

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from nexus_platform_server import model_fetch as mf
from nexus_platform_server.model_fetch import ModelFetcher, Pin

FILES = {"a.bin": b"alpha" * 100, "b.json": b'{"k": 1}'}
PINS = {n: Pin(hashlib.sha256(b).hexdigest(), len(b)) for n, b in FILES.items()}


class _Server:
    def __init__(self) -> None:
        self.routes: dict[str, object] = {}  # path -> bytes | ("redirect", url) | int
        self.hits: list[str] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: object) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                outer.hits.append(self.path)
                r = outer.routes.get(self.path)
                if isinstance(r, int):
                    self.send_response(r)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif isinstance(r, tuple):
                    self.send_response(302)
                    self.send_header("Location", r[1])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif isinstance(r, bytes):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(r)))
                    self.end_headers()
                    self.wfile.write(r)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}/m"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def serve_all(self) -> None:
        for n, b in FILES.items():
            self.routes[f"/m/{n}"] = b

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def srv():
    s = _Server()
    yield s
    s.close()


def _fetcher(tmp_path: Path, srv: _Server, **kw) -> ModelFetcher:
    return ModelFetcher(tmp_path / "models", srv.base, pins=PINS, backoff=0, timeout=5, **kw)


def test_success_downloads_and_verifies(tmp_path, srv):
    srv.serve_all()
    f = _fetcher(tmp_path, srv)
    assert f.ensure() is True
    assert f.status()["state"] == "ready"
    for n, b in FILES.items():
        assert (f.dir / n).read_bytes() == b
    assert not list(f.dir.glob("*.part"))


def test_existing_valid_files_are_reused(tmp_path, srv):
    srv.serve_all()
    f = _fetcher(tmp_path, srv)
    assert f.ensure()
    srv.hits.clear()
    assert _fetcher(tmp_path, srv).ensure()
    assert srv.hits == []


def test_wrong_hash_is_discarded(tmp_path, srv):
    srv.serve_all()
    srv.routes["/m/a.bin"] = b"x" * len(FILES["a.bin"])  # same size, different content
    f = _fetcher(tmp_path, srv, attempts=2)
    assert f.ensure() is False
    st = f.status()
    assert st["state"] == "error" and "SHA-256" in st["reason"]
    assert not (f.dir / "a.bin").exists() and not list(f.dir.glob("*.part"))


def test_corrupt_existing_file_is_replaced(tmp_path, srv):
    srv.serve_all()
    d = tmp_path / "models"
    d.mkdir()
    (d / "a.bin").write_bytes(b"corrupt")
    f = _fetcher(tmp_path, srv)
    assert f.ensure()
    assert (d / "a.bin").read_bytes() == FILES["a.bin"]


def test_verify_only_does_not_download(tmp_path, srv):
    srv.serve_all()
    f = _fetcher(tmp_path, srv)
    assert f.ensure(download=False) is False
    assert srv.hits == [] and f.status()["state"] == "error"


def test_offline_ends_in_error(tmp_path):
    s = _Server()
    base = s.base
    s.close()  # porta fechada
    f = ModelFetcher(tmp_path / "m", base, pins=PINS, attempts=2, backoff=0, timeout=2)
    assert f.ensure() is False
    assert f.status()["state"] == "error"


def test_retry_recovers_from_transient_error(tmp_path, srv):
    srv.serve_all()
    real = dict(srv.routes)
    srv.routes["/m/a.bin"] = 503
    f = _fetcher(tmp_path, srv, attempts=3)
    orig = f._download
    calls = {"n": 0}

    def flaky(name, pin):
        calls["n"] += 1
        if calls["n"] == 2:
            srv.routes.update(real)
        return orig(name, pin)

    f._download = flaky  # type: ignore[method-assign]
    assert f.ensure() is True
    assert calls["n"] >= 2


def test_oversize_body_is_refused_and_leaves_no_files(tmp_path, srv):
    srv.serve_all()
    srv.routes["/m/a.bin"] = FILES["a.bin"] + b"EXTRA"
    f = _fetcher(tmp_path, srv, attempts=1)
    assert f.ensure() is False
    assert "exceeds" in f.status()["reason"]
    assert not (f.dir / "a.bin").exists() and not list(f.dir.glob("*.part"))


def test_truncated_body_is_refused(tmp_path, srv):
    srv.serve_all()
    srv.routes["/m/a.bin"] = FILES["a.bin"][:-1]
    f = _fetcher(tmp_path, srv, attempts=1)
    assert f.ensure() is False
    assert not (f.dir / "a.bin").exists()


def test_atomic_write_keeps_previous_file_on_failure(tmp_path, srv):
    """The destination only appears complete: a mid-way failure does not leave a partial `a.bin`."""
    srv.serve_all()
    srv.routes["/m/a.bin"] = 500
    f = _fetcher(tmp_path, srv, attempts=1)
    assert f.ensure() is False
    assert not (f.dir / "a.bin").exists()


def test_redirect_to_external_host_is_refused(tmp_path, srv):
    srv.serve_all()
    srv.routes["/m/a.bin"] = ("redirect", "http://evil.example.com/a.bin")
    f = _fetcher(tmp_path, srv, attempts=3)
    assert f.ensure() is False
    assert "redirect refused" in f.status()["reason"]
    assert srv.hits.count("/m/a.bin") == 1  # policy: no retry


def test_redirect_within_mirror_host_is_followed(tmp_path, srv):
    srv.serve_all()
    srv.routes["/m/a.bin"] = ("redirect", "/m/real-a")
    srv.routes["/m/real-a"] = FILES["a.bin"]
    assert _fetcher(tmp_path, srv).ensure() is True


def test_default_origin_only_https_huggingface(tmp_path):
    f = ModelFetcher(tmp_path)
    assert f.base.startswith("https://huggingface.co/afterbuild/spawn-router/resolve/" + mf.REVISION)
    assert f._host_allowed("https://cdn-lfs.huggingface.co/x")
    assert f._host_allowed("https://cas-bridge.xethub.hf.co/x")
    assert not f._host_allowed("http://huggingface.co/x")  # no TLS
    assert not f._host_allowed("https://huggingface.co.evil.com/x")
    assert not f._host_allowed("https://evil.com/huggingface.co")


def test_pins_never_include_pickle_or_fp32():
    assert "model.pt" not in mf.PINNED_FILES
    assert all(not n.endswith((".pt", ".pth", ".pkl", ".bin")) for n in mf.PINNED_FILES)
    assert "spawn_router.onnx" not in mf.PINNED_FILES
    assert all(len(p.sha256) == 64 for p in mf.PINNED_FILES.values())


def test_start_runs_in_background_thread(tmp_path, srv):
    srv.serve_all()
    f = _fetcher(tmp_path, srv)
    f.start()
    f.join(10)
    assert f.ready


def test_cli_exit_codes(tmp_path, srv, monkeypatch, capsys):
    srv.serve_all()
    monkeypatch.setattr(mf, "PINNED_FILES", PINS)  # the CLI uses the module's pins
    # ModelFetcher takes PINNED_FILES in __init__ via default: re-read the global
    assert mf.main(["--dir", str(tmp_path / "ok"), "--base", srv.base]) == 0
    assert "OK" in capsys.readouterr().out
    srv.routes["/m/a.bin"] = 404
    assert mf.main(["--dir", str(tmp_path / "bad"), "--base", srv.base]) == 1
    assert "ERRO" in capsys.readouterr().err
