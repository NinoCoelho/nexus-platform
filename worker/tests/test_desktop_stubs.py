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
