"""POST /vault/versions: cheap change tokens so clients notice edits by others."""
from __future__ import annotations

from platform_core import vault


def test_file_versions_change_on_write_and_null_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_vault_root", lambda: tmp_path)
    (tmp_path / "b.md").write_text("one")
    v1 = vault.file_versions(["b.md", "nope.md", "../escape.md"])
    assert v1["b.md"] and v1["nope.md"] is None and v1["../escape.md"] is None
    (tmp_path / "b.md").write_text("two!")
    assert vault.file_versions(["b.md"])["b.md"] != v1["b.md"]
    assert vault.file_versions(["b.md"]) == vault.file_versions(["b.md"])


def test_versions_route(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.vault import router

    monkeypatch.setattr(vault, "_vault_root", lambda: tmp_path)
    (tmp_path / "x.md").write_text("a")
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.post("/vault/versions", json={"paths": ["x.md", "gone.md"]})
    assert r.status_code == 200
    v = r.json()["versions"]
    assert v["x.md"] and v["gone.md"] is None
    assert c.post("/vault/versions", json={"paths": "x.md"}).status_code == 422
