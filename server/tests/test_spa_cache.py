# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""index.html nunca fica em cache: um rebuild da UI tem de chegar no próximo reload."""

from __future__ import annotations

from fastapi.testclient import TestClient

from conftest import make_config
from nexus_platform_server.app import create_app


def test_index_and_spa_fallback_are_no_cache(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (dist / "assets" / "index-abc.js").write_text("1", encoding="utf-8")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    app = create_app(make_config(tmp_path))
    with TestClient(app) as c:
        for path in ("/", "/algum/caminho/spa"):
            r = c.get(path)
            assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
        assert c.get("/favicon.svg").headers["cache-control"] == "no-cache"
        assert "no-cache" not in c.get("/assets/index-abc.js").headers.get("cache-control", "")
