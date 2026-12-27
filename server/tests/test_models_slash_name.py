"""Model names with a slash (MLX/Hugging Face ids) must reach the admin routes: the
UI sends %2F, which is decoded before routing."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus_platform_server import routes_models
from nexus_platform_server.db import PlatformStore
from test_models_v21 import _provider_with_key


def test_slash_in_model_name(tmp_path: Path, monkeypatch) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    monkeypatch.setattr(routes_models, "_master", lambda request: None)
    monkeypatch.setattr(routes_models, "_store", lambda request: store)
    app = FastAPI()
    app.include_router(routes_models.admin_router)
    client = TestClient(app)
    base = routes_models.admin_router.prefix
    pid = _provider_with_key(store)
    name = "org/Model-4bit"
    created = client.post(f"{base}/models", json={"name": name, "provider_id": pid, "upstream_model": name})
    assert created.status_code == 200, created.text

    url = f"{base}/models/{quote(name, safe='')}"
    patched = client.patch(url, json={"input_price": 2.0})
    assert patched.status_code == 200, patched.text
    assert client.delete(url).status_code == 200
