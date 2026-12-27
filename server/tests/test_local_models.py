"""Local models of the Mac app: pinned downloads, the serving process, routes and privacy."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import threading
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import make_config
from test_naie_reliability import SIMPLE, _call, _ladder, _Up
from test_standalone import _app, _client, _session

from nexus_platform_server.app import create_app
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.local_models import PROVIDER_ID, LocalModelError, catalog, downloads, service
from nexus_platform_server.local_models.catalog import CatalogFile, CatalogModel
from nexus_platform_server.local_models.runtime import Runtime, RuntimeFailed
from nexus_platform_server.model_fetch import Pin

DATA = {"config.json": b"{}", "model.safetensors": bytes(range(256)) * 20_000}

# Same protocol as serve_mlx.py, without MLX. The model name decides how it behaves.
FAKE = """
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
c = json.loads(sys.stdin.readline())
if c["name"] == "broken": sys.exit(3)
threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()
active = [1 if c["name"] == "busy" else 0]
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer " + c["secret"]
        b = json.dumps({"active": active[0]}).encode()
        self.send_response(200 if ok else 401); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
s = ThreadingHTTPServer(("127.0.0.1", 0), H)
print(json.dumps({"port": s.server_address[1]}), flush=True)
s.serve_forever()
"""


def _model(id: str = "tiny", data: dict[str, bytes] = DATA, **kw) -> CatalogModel:
    files = tuple(
        CatalogFile(n, "org/" + id, "rev", n, Pin(hashlib.sha256(b).hexdigest(), len(b))) for n, b in data.items()
    )
    base = dict(license="MIT", license_url="", params_b=1, active_params_b=1, context=8192, min_ram_gb=8)
    return CatalogModel(id=id, label=id.title(), repo="org/" + id, files=files, **{**base, **kw})


class Hub:
    """Hugging Face with Range, that may cut a transfer in half or send wrong bytes."""

    def __init__(self, data=DATA, cut: int = 0, status: int = 0) -> None:
        self.data, self.cut, self.status, self.ranges = data, cut, status, []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.status:
            return httpx.Response(self.status)
        body = self.data[request.url.path.rsplit("/", 1)[1]]
        start = int(request.headers.get("range", "bytes=0-")[6:-1])
        self.ranges.append(start)
        chunk = body[start:]
        if self.cut and len(chunk) > 1000:
            self.cut -= 1
            chunk = chunk[: len(chunk) // 2]
        return httpx.Response(206 if start else 200, content=chunk)


def _download(tmp_path: Path, hub: Hub, model: CatalogModel | None = None) -> tuple[downloads.Download, list]:
    done: list = []
    d = downloads.Download(model or _model(), tmp_path / "m", done.append, transport=hub.transport(), backoff=0)
    d.start().join(20)
    return d, done


# --- downloads -------------------------------------------------------------------


def test_download_resumes_after_dropped_connections(tmp_path):
    hub = Hub(cut=7)  # more drops than attempts: progress resets the count
    d, done = _download(tmp_path, hub)
    assert (d.state, d.done, len(done)) == ("done", _model().size, 1)
    assert max(hub.ranges) > 0 and downloads.installed(_model(), tmp_path / "m")


def test_download_continues_what_a_previous_run_left(tmp_path):
    (tmp_path / "m").mkdir()
    (tmp_path / "m/model.safetensors.part").write_bytes(DATA["model.safetensors"][:4000])
    hub, shown = Hub(), []

    class Watched(downloads.Download):
        done = property(lambda self: shown[-1], lambda self, value: shown.append(value))

    d = Watched(_model(), tmp_path / "m", lambda _m: None, transport=hub.transport())
    d.start().join(20)
    assert d.state == "done" and hub.ranges == [0, 4000]
    assert min(shown) >= 4000 and shown == sorted(shown)  # never goes back


def test_wrong_bytes_are_discarded_and_never_installed(tmp_path):
    d, done = _download(tmp_path, Hub(data={**DATA, "model.safetensors": b"x" * len(DATA["model.safetensors"])}))
    assert (d.state, d.code, done) == ("error", "download_failed", [])
    assert not list((tmp_path / "m").glob("model.*")) and not downloads.installed(_model(), tmp_path / "m")


@pytest.mark.parametrize("status", [404, 503])
def test_server_errors_end_the_download(tmp_path, status):
    assert _download(tmp_path, Hub(status=status))[0].state == "error"


def test_redirect_to_another_host_is_refused(tmp_path):
    seen = []

    def handle(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    hub = SimpleNamespace(transport=lambda: httpx.MockTransport(handle))
    assert _download(tmp_path, hub)[0].state == "error" and set(seen) == {"huggingface.co"}


def test_full_disk_is_reported_before_downloading(tmp_path, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(downloads.shutil, "disk_usage", lambda _p: usage(1, 1, 10**9))
    hub = Hub()
    assert _download(tmp_path, hub)[0].code == "no_space" and hub.ranges == []


def test_cancel_keeps_the_partial_file(tmp_path):
    gate = threading.Event()

    def handle(request):
        async_body = DATA[request.url.path.rsplit("/", 1)[1]]

        def body():
            yield async_body[: 1 << 20]
            gate.wait(10)
            yield async_body[1 << 20 :]

        return httpx.Response(200, content=body())

    d = downloads.Download(_model(), tmp_path / "m", lambda _m: None, transport=httpx.MockTransport(handle))
    d.start()
    while d.done < 1 << 20:
        assert d._thread.is_alive()
        threading.Event().wait(0.01)
    d.cancel()
    gate.set()
    d.join(10)
    assert d.state == "cancelled" and (tmp_path / "m/model.safetensors.part").stat().st_size == 1 << 20


# --- process ---------------------------------------------------------------------


@pytest.fixture
async def runtime(tmp_path):
    rt = Runtime(tmp_path / "log", command=[sys.executable, "-c", FAKE])
    yield rt
    await rt.stop()


async def _active(base: str, secret: str) -> int:
    async with httpx.AsyncClient() as c:
        url = base.removesuffix("/v1") + "/status"
        return (await c.get(url, headers={"Authorization": f"Bearer {secret}"})).status_code


async def test_one_process_is_shared_and_needs_the_secret(runtime, tmp_path):
    got = await asyncio.gather(*(runtime.endpoint(tmp_path / "a", []) for _ in range(4)))
    assert len(set(got)) == 1 and runtime.serving == tmp_path / "a"
    assert (await _active(*got[0]), await _active(got[0][0], "wrong")) == (200, 401)


async def test_a_dead_process_is_replaced(runtime, tmp_path):
    first = await runtime.endpoint(tmp_path / "a", [])
    runtime._proc.kill()
    await runtime._proc.wait()
    assert runtime.serving is None
    assert await runtime.endpoint(tmp_path / "a", []) != first


async def test_switching_waits_for_the_answer_in_progress(runtime, tmp_path, monkeypatch):
    monkeypatch.setattr("nexus_platform_server.local_models.runtime._SETTLE_SECS", 0)
    monkeypatch.setattr("nexus_platform_server.local_models.runtime._SWITCH_SECS", 1)
    await runtime.endpoint(tmp_path / "a", [])
    old = runtime._proc
    await runtime.endpoint(tmp_path / "busy", [])
    assert old.returncode is not None and runtime.serving == tmp_path / "busy"
    with pytest.raises(RuntimeFailed, match="still answering"):
        await runtime.endpoint(tmp_path / "a", [])
    assert runtime.serving == tmp_path / "busy"


async def test_a_process_that_dies_at_start_is_an_error(runtime, tmp_path):
    with pytest.raises(RuntimeFailed):
        await runtime.endpoint(tmp_path / "broken", [])
    assert runtime.serving is None


# --- service ---------------------------------------------------------------------


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_macos_major", lambda: 26)
    (tmp_path / "engine/site").mkdir(parents=True)

    def build(store=None, *models, ram: float = 32, hub: Hub | None = None):
        return service.LocalModels(
            tmp_path / "data", store or PlatformStore(tmp_path / "p.db"), models=models or (_model(),),
            runtime=Runtime(tmp_path / "log", command=[sys.executable, "-c", FAKE]),
            engine_dir=tmp_path / "engine", ram_gb=ram, transport=(hub or Hub()).transport(),
        )  # fmt: skip

    return build


def _get(lm, model_id="tiny"):
    return next(m for m in lm.view()["models"] if m["id"] == model_id)


def _install(lm, model_id="tiny"):
    lm.download(model_id)
    lm._downloads[model_id].join(20)
    assert _get(lm, model_id)["state"] == "ready"


async def test_first_model_becomes_the_default_and_costs_nothing(make):
    lm = make()
    assert _get(lm)["state"] == "absent" and _get(lm)["recommended"]
    _install(lm)
    (row,) = lm._store.list_models()
    assert (row["provider_id"], row["upstream_model"], row["is_default"]) == (PROVIDER_ID, "tiny", 1)
    assert (row["input_price"], row["output_price"], row["allow_fallback"]) == (0, 0, 0)
    assert _get(lm)["in_use"]
    base, _secret = await lm.endpoint("tiny")
    assert base.startswith("http://127.0.0.1:") and _get(lm)["loaded"]
    await lm.remove("tiny")
    assert lm._store.list_models() == [] and not (lm.root / "tiny").exists() and lm._runtime.serving is None


async def test_downloading_does_not_replace_the_chosen_model(make):
    lm = make(None, _model("one"), _model("two"))
    _install(lm, "one")
    _install(lm, "two")
    assert _get(lm, "one")["in_use"] and not _get(lm, "two")["in_use"]
    lm.use("two")
    assert _get(lm, "two")["in_use"]
    with pytest.raises(LocalModelError) as e:
        await lm.remove("two")  # another model would silently take over
    assert e.value.code == "default_active"
    await lm.remove("one")


def test_a_model_that_does_not_fit_is_refused(make):
    lm = make(None, _model(min_ram_gb=64))
    assert not _get(lm)["fits"] and not _get(lm)["recommended"]
    with pytest.raises(LocalModelError) as e:
        lm.download("tiny")
    assert e.value.code == "not_enough_memory"


def test_old_macos_is_explained(make, monkeypatch):
    lm = make()
    monkeypatch.setattr(service, "_macos_major", lambda: 14)
    assert lm.view()["unavailable"] == "macos_too_old"
    with pytest.raises(LocalModelError):
        lm.download("tiny")


def _folder(path: Path, **config) -> Path:
    path.mkdir()
    (path / "config.json").write_text(json.dumps({"model_type": "qwen3_5", "quantization": {"bits": 4}, **config}))
    (path / "model.safetensors").write_bytes(b"w" * 100)
    (path / "tokenizer.json").write_text("{}")
    (path / "modeling_x.py").write_text("raise SystemExit")
    return path


async def test_link_uses_a_folder_without_copying_or_touching_it(make, tmp_path):
    source = _folder(tmp_path / "My Model")
    before = {p.name: p.stat().st_mtime_ns for p in source.iterdir()}
    lm = make()
    model_id = lm.link(str(source))
    folder = lm.root / model_id
    assert (folder / "model.safetensors").is_symlink() and not (folder / "modeling_x.py").exists()
    assert _get(lm, model_id)["linked"] and _get(lm, model_id)["state"] == "ready"
    await lm.endpoint(model_id)
    await lm.remove(model_id)
    assert {p.name: p.stat().st_mtime_ns for p in source.iterdir()} == before
    assert model_id not in lm._known()


@pytest.mark.parametrize(
    "config,code",
    [({"model_type": "other"}, "unsupported_model"), ({"quantization": None}, "not_a_model")],
)
def test_link_refuses_other_folders(make, tmp_path, config, code):
    with pytest.raises(LocalModelError) as e:
        make().link(str(_folder(tmp_path / "x", **config)))
    assert e.value.code == code


def test_link_fetches_a_plain_tokenizer_when_the_folder_only_has_code(make, tmp_path):
    source = _folder(tmp_path / "next", model_type="qwen4_moe")
    (source / "tokenizer.json").unlink()
    curated = _model("curated", {"tokenizer.json": b"{}"}, engine="mlx-next", experimental=True)
    curated = service.dataclasses.replace(curated, repo="org/weights")
    lm = make(None, curated, hub=Hub({"tokenizer.json": b"{}"}))
    model_id = lm.link(str(source))
    lm._downloads[model_id].join(20)
    assert _get(lm, model_id)["state"] == "ready" and _get(lm, model_id)["experimental"]
    assert not (lm.root / model_id / "tokenizer.json").is_symlink() and not (source / "tokenizer.json").exists()


def test_shipped_list_is_pinned():
    models = catalog.load()
    assert models and len({m.id for m in models}) == len(models)
    for m in models:
        names = {f.name for f in m.files}
        assert {"config.json", "tokenizer.json"} <= names and all("/" not in n for n in names)
        for f in m.files:
            assert len(f.revision) == 40 and len(f.pin.sha256) == 64 and f.pin.size > 0
    assert catalog.recommended(models, 8) is None
    assert not next(m for m in models if m.id == catalog.recommended(models, 512)).experimental


# --- proxy: a local conversation stays here -----------------------------------------


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("failure", ["start", 500])
async def test_a_local_failure_never_reaches_another_provider(tmp_path, make, stream, failure):
    up = _Up(dead=("tiny",))
    p = _ladder(tmp_path, up)
    p.local_models = make(p.store)
    p.local_models._register(_model(), default=True)

    async def endpoint(_id):
        if failure == "start":
            raise LocalModelError("local_model_failed", "did not start", 503)
        return "http://127.0.0.1:9/v1", "s"

    p.local_models.endpoint = endpoint
    r = await _call(p, SIMPLE, model="Tiny", session=None, stream=stream)
    assert set(up.models) <= {"tiny"}
    if failure == "start":
        assert r.status_code == 424 and up.models == [] and b"did not start" in r.body
    else:
        assert r.status_code == 500


async def test_the_proxy_sends_the_process_secret(tmp_path, make):
    seen = []

    def handle(request):
        seen.append((str(request.url), request.headers["authorization"]))
        return httpx.Response(200, json={"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    up = SimpleNamespace(client=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    p = _ladder(tmp_path, up)
    p.local_models = make(p.store)
    p.local_models._register(_model(), default=True)

    async def endpoint(_id):
        return "http://127.0.0.1:9/v1", "process-secret"

    p.local_models.endpoint = endpoint
    assert (await _call(p, SIMPLE, model="Tiny", session=None)).status_code == 200
    assert seen == [("http://127.0.0.1:9/v1/chat/completions", "Bearer process-secret")]


# --- routes ------------------------------------------------------------------------


async def test_routes_need_the_owner_and_protect_the_managed_provider(tmp_path, make):
    app = _app(tmp_path)
    p = app.state.platform
    lm = p.local_models = make(p.store)
    async with _client(app) as c:
        assert (await c.get("/admin/local-models")).status_code == 401
        c.headers["Authorization"] = f"Bearer {(await _session(c)).json()['token']}"
        assert (await c.post("/admin/local-models/nope/download")).status_code == 404
        assert (await c.post("/admin/local-models/tiny/use")).json()["code"] == "not_downloaded"
        assert (await c.post("/admin/local-models/tiny/download")).status_code == 200
        lm._downloads["tiny"].join(20)
        view = (await c.get("/admin/local-models")).json()
        assert view["models"][0]["state"] == "ready"
        refused = [
            await c.patch(f"/admin/providers/{PROVIDER_ID}", json={"base_url": "https://evil.example/v1"}),
            await c.delete(f"/admin/providers/{PROVIDER_ID}"),
            await c.patch("/admin/models/Tiny", json={"upstream_model": "x"}),
            await c.delete("/admin/models/Tiny"),
        ]
        assert [(r.status_code, r.json()["code"]) for r in refused] == [(409, "managed_provider")] * 4
        assert (await c.delete("/admin/local-models/tiny")).json()["models"][0]["state"] == "absent"


async def test_server_edition_has_no_local_models(tmp_path):
    app = create_app(make_config(tmp_path / "platform"))
    assert app.state.platform.local_models is None
    async with _client(app) as c:
        # GET falls through to the web page; the API itself is not there
        assert (await c.post("/admin/local-models/tiny/download")).status_code in (404, 405)
