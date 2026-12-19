# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Screenshots de tools (desktop_observe) entram no contexto como imagem só para modelos com vision."""

import asyncio
import json

import pytest

from platform_core.agent._loom_bridge.message import _loom_to_nexus_message
from platform_core.agent.llm._payload import prepare_messages
from platform_core.agent.llm.openai import _encode_msg
from platform_core.agent.loop.helpers import (
    STALE_TOOL_IMAGE_TEXT,
    TOOL_IMAGE_MARKER,
    drop_stale_tool_images,
    tool_image_message,
    tool_result_image,
)


def _result(path: str = ".desktop/1700000000000000000.jpg") -> str:
    return json.dumps({"ok": True, "result": {"image": {"vault_path": path, "mime": "image/jpeg", "width": 1280, "height": 720}}})


def test_accepts_only_desktop_screenshots_inside_the_vault() -> None:
    assert tool_result_image(_result()) == (".desktop/1700000000000000000.jpg", "image/jpeg", 1280, 720)
    for bad in ["../secrets.env", "/etc/passwd", ".desktop/../x.jpg", "notes/a.jpg", ".desktop/a.png", ".desktop/"]:
        assert tool_result_image(_result(bad)) is None, bad
    assert tool_result_image("not json") is None
    assert tool_result_image(None) is None
    assert tool_result_image(json.dumps({"ok": False, "error": {"code": "halted"}})) is None


def test_only_the_latest_screenshot_stays_in_context() -> None:
    old = tool_image_message("desktop_observe", ".desktop/1.jpg", "image/jpeg", 10, 10)
    new = tool_image_message("desktop_observe", ".desktop/2.jpg", "image/jpeg", 10, 10)
    # o loop limpa os antigos ANTES de acrescentar o novo
    out = drop_stale_tool_images([old]) + [new]
    assert out[0].content == STALE_TOOL_IMAGE_TEXT
    assert out[1] is new
    assert new.content[0].text.startswith(TOOL_IMAGE_MARKER)


@pytest.fixture()
def fake_vault(monkeypatch):
    import platform_core.multimodal as mm

    monkeypatch.setattr(mm, "read_vault_bytes", lambda p: b"\xff\xd8fake-jpeg")


def _encoded_for(model: str) -> dict:
    msg = _loom_to_nexus_message(tool_image_message("desktop_observe", ".desktop/1.jpg", "image/jpeg", 1280, 720))
    prepared = asyncio.run(prepare_messages(model, [msg]))
    return _encode_msg(prepared[0])


def test_vision_model_gets_the_image(fake_vault) -> None:
    content = _encoded_for("glm-5.3-flash")["content"]
    assert any(p["type"] == "image_url" and p["image_url"]["url"].startswith("data:image/jpeg;base64,") for p in content)


def test_non_vision_model_gets_text_only(fake_vault) -> None:
    content = _encoded_for("glm-5.2")["content"]
    assert all(p["type"] == "text" for p in content)
    assert any("image attached" in p["text"] or "does not support vision" in p["text"] for p in content)
