# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Global branding: validation (colors, logo, SVG, font.url), permission and live reading."""

from __future__ import annotations

import base64
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.branding import validate_branding
from nexus_platform_server.errors import ApiProblem

COLORS = {"primary": "#112233", "accent": "#AABBCC", "background": "#ffffff", "surface": "#f0f0f0", "text": "#000000"}


def _uri(data: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def _body(**kw):
    return {"name": "Acme", "logo": None, "colors": dict(COLORS), "font": {"family": "Inter", "url": None}, **kw}


def test_valid_and_normalizes():
    out = validate_branding(_body(logo=_uri(b"\x89PNG"), font={"family": "Inter", "url": "https://fonts.example/c.css"}))
    assert out["colors"]["accent"] == "#aabbcc"
    assert out["updated_at"] and out["font"]["url"].startswith("https://")


@pytest.mark.parametrize("bad", ["red", "#fff", "#gggggg", "#1234567", None, "javascript:1"])
def test_invalid_color(bad):
    b = _body()
    b["colors"]["primary"] = bad
    with pytest.raises(ApiProblem):
        validate_branding(b)


def test_missing_color_key():
    b = _body()
    del b["colors"]["text"]
    with pytest.raises(ApiProblem):
        validate_branding(b)


@pytest.mark.parametrize(
    "svg",
    [
        b"<svg><script>alert(1)</script></svg>",
        b'<svg onload="x()"></svg>',
        b'<svg><a href="javascript:alert(1)"/></svg>',
        b"<svg><foreignObject/></svg>",
    ],
)
def test_malicious_svg(svg):
    with pytest.raises(ApiProblem):
        validate_branding(_body(logo=_uri(svg, "image/svg+xml")))


def test_clean_svg_ok():
    validate_branding(_body(logo=_uri(b'<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>', "image/svg+xml")))


def test_logo_size_mime_and_format():
    with pytest.raises(ApiProblem):
        validate_branding(_body(logo=_uri(b"x" * (300 * 1024 + 1))))
    with pytest.raises(ApiProblem):
        validate_branding(_body(logo=_uri(b"GIF89a", "image/gif")))
    with pytest.raises(ApiProblem):
        validate_branding(_body(logo="https://evil/x.png"))
    with pytest.raises(ApiProblem):
        validate_branding(_body(logo="data:image/png;base64,@@@"))


@pytest.mark.parametrize("url", ["http://f/c.css", "javascript:alert(1)", "https://f/c.css\"onload=", "//f/c.css"])
def test_font_url_https_only(url):
    with pytest.raises(ApiProblem):
        validate_branding(_body(font={"family": "X", "url": url}))


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
    a = app.state.platform.auth
    app.state.master = a.create_user("m@x.com", "pw123456", role="master", plan_id=None)
    app.state.user = a.create_user("u@x.com", "pw123456", role="user", plan_id=None)
    return app


async def test_permission_and_roundtrip(app):
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    async with c:
        assert (await c.put("/admin/settings/branding", json=_body())).status_code == 401
        tok = app.state.platform.auth.login("u@x.com", "pw123456", user_agent="pytest")["token"]
        r = await c.put("/admin/settings/branding", json=_body(), headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 403
        tok = app.state.platform.auth.login("m@x.com", "pw123456", user_agent="pytest")["token"]
        h = {"Authorization": f"Bearer {tok}"}
        assert (await c.put("/admin/settings/branding", json=_body(name="Z"), headers=h)).status_code == 200
        assert (await c.get("/admin/settings/branding", headers=h)).json()["name"] == "Z"
        bad = _body()
        bad["colors"]["primary"] = "nope"
        assert (await c.put("/admin/settings/branding", json=bad, headers=h)).status_code == 422
