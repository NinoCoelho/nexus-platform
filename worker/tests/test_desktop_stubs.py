# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

import base64
import json

import pytest

from nexus_platform_worker import local_tools


def _raw(data: bytes | None) -> str:
    image = {"mime": "image/jpeg", "width": 4, "height": 3}
    if data is not None:
        image["data_b64"] = base64.b64encode(data).decode()
    return json.dumps({"ok": True, "result": {"image": image, "scale": {"x": 2, "y": 2}}})


@pytest.fixture()
def vault(tmp_path, monkeypatch):
    import platform_core.vault as v

    monkeypatch.setattr(v, "resolve_path", lambda rel: tmp_path / rel)
    return tmp_path


def test_screenshot_goes_to_vault_not_into_the_result(vault) -> None:
    out = json.loads(local_tools._store_desktop_image(_raw(b"\xff\xd8jpeg")))
    image = out["result"]["image"]
    assert "data_b64" not in image
    assert (vault / image["vault_path"]).read_bytes() == b"\xff\xd8jpeg"
    assert out["result"]["scale"] == {"x": 2, "y": 2}


def test_errors_and_missing_images_pass_through(vault) -> None:
    err = json.dumps({"ok": False, "error": {"code": "halted"}})
    assert local_tools._store_desktop_image(err) == err
    assert local_tools._store_desktop_image("not json") == "not json"
    no_img = _raw(None)
    assert local_tools._store_desktop_image(no_img) == no_img


def test_only_the_latest_screenshots_are_kept(vault, monkeypatch) -> None:
    monkeypatch.setattr(local_tools, "_DESKTOP_KEEP", 3)
    for _ in range(6):
        local_tools._store_desktop_image(_raw(b"x"))
    assert len(list((vault / ".desktop").glob("*.jpg"))) == 3


class _Registry:
    def __init__(self):
        self.handlers = {}

    def has(self, name):
        return name in self.handlers

    def register(self, handler):
        self.handlers[handler.tool.name] = handler


@pytest.fixture()
def stubs(monkeypatch, vault):
    import nexus_platform_worker.bridge as bridge

    calls: list[str] = []

    def fake_proxy(gateway_url, token, tool, approve=None):
        async def run(args):
            calls.append(tool)
            return _raw(b"jpg") if tool == "desktop_observe" else json.dumps({"ok": True})

        return run

    monkeypatch.setattr(bridge, "make_bridge_proxy", fake_proxy)
    reg = _Registry()
    assert sorted(local_tools.register_desktop_tools(reg, gateway_url="http://gw", instance_token="t")) == [
        "desktop_act",
        "desktop_observe",
    ]
    return reg, calls


async def _invoke(reg, name):
    res = await reg.handlers[name]._fn({"action": "click", "x": 1, "y": 1} if name == "desktop_act" else {})
    return json.loads(res)


@pytest.mark.asyncio
async def test_non_vision_model_is_refused_without_touching_the_satellite(stubs, monkeypatch) -> None:
    from platform_core import desktop_gate

    reg, calls = stubs
    monkeypatch.setattr(desktop_gate, "turn_has_vision", lambda: False)
    monkeypatch.setattr(desktop_gate, "vision_model_ids", lambda: ["glm-5.3-flash"])
    for name in ("desktop_observe", "desktop_act"):
        out = await _invoke(reg, name)
        assert out["ok"] is False and out["error"]["code"] == "vision_model_required"
        assert "glm-5.3-flash" in out["error"]["message"]
    assert calls == []  # nothing was captured or sent to the satellite


@pytest.mark.asyncio
async def test_vision_model_reaches_the_satellite(stubs, monkeypatch) -> None:
    from platform_core import desktop_gate

    reg, calls = stubs
    monkeypatch.setattr(desktop_gate, "turn_has_vision", lambda: True)
    assert (await _invoke(reg, "desktop_observe"))["ok"] is True
    assert (await _invoke(reg, "desktop_act"))["ok"] is True
    assert calls == ["desktop_observe", "desktop_act"]


def test_bot_identity_none_without_session() -> None:
    from nexus_platform_worker import bridge

    assert bridge._bot_identity() is None


def test_old_screenshots_are_dropped_even_within_the_keep_window(vault) -> None:
    import os
    import time

    local_tools._store_desktop_image(_raw(b"x"))
    folder = vault / ".desktop"
    old = next(folder.glob("*.jpg"))
    stale = time.time() - 31 * 60
    os.utime(old, (stale, stale))
    local_tools._store_desktop_image(_raw(b"y"))
    assert not old.exists()
    assert len(list(folder.glob("*.jpg"))) == 1
