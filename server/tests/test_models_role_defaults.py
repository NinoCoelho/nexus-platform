# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Default model for chat plan mode / execution: one of each, marking promotes, editing the model
doesn't reset the role, and the user's selector receives the flags."""

from __future__ import annotations

from pathlib import Path

import pytest

from nexus_platform_server import routes_models
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.routes_models import ModelPatch, ModelPayload
from test_models_ctx_vision import _request  # noqa: F401  (reuso do request fake)
from test_models_router import _config, _user_request
from test_models_v21 import _provider_with_key


def _setup(tmp_path: Path):
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    pid = _provider_with_key(store)
    for n in ("a", "b"):
        routes_models.create_model(ModelPayload(name=n, provider_id=pid, upstream_model=n), request)
    return store, request


def test_roles_are_unique_and_promote(tmp_path: Path) -> None:
    store, request = _setup(tmp_path)
    r = routes_models.patch_model("a", ModelPatch(default_plan=True, default_execute=True), request)
    assert r["default_plan"] is True and r["default_execute"] is True
    routes_models.patch_model("b", ModelPatch(default_plan=True), request)
    rows = {m["name"]: m for m in routes_models.list_models(request)}
    assert rows["b"]["default_plan"] is True and rows["a"]["default_plan"] is False
    assert rows["a"]["default_execute"] is True, "the other role is not affected"
    routes_models.patch_model("b", ModelPatch(default_plan=False), request)
    assert not any(m["default_plan"] for m in routes_models.list_models(request))


def test_editing_a_model_keeps_its_roles(tmp_path: Path) -> None:
    _, request = _setup(tmp_path)
    routes_models.patch_model("a", ModelPatch(default_execute=True), request)
    after = routes_models.patch_model("a", ModelPatch(input_price=3.0, vision=True), request)
    assert after["default_execute"] is True


def test_renaming_keeps_roles_and_disabled_cannot_hold_one(tmp_path: Path) -> None:
    from nexus_platform_server.errors import ApiProblem  # type: ignore[attr-defined]

    _, request = _setup(tmp_path)
    routes_models.patch_model("a", ModelPatch(default_plan=True), request)
    renamed = routes_models.patch_model("a", ModelPatch(name="a2"), request)
    assert renamed["default_plan"] is True
    with pytest.raises(ApiProblem):
        routes_models.patch_model("b", ModelPatch(enabled=False, default_plan=True), request)


def test_user_catalog_exposes_the_flags(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan("g1", "team", None, 25, 0, 20, "pool", "{}")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    for n in ("m1", "m2"):
        store.upsert_model(name=n, base_url="https://api.x.com/v1", api_key_env="K", upstream_model=n,
                           input_price=1, output_price=1, is_default=n == "m1", enabled=True)
    store.set_model_role_default("m2", "plan", True)
    store.set_model_role_default("m1", "execute", True)
    view = routes_models.list_my_models(_user_request(store, _config(tmp_path)))
    by = {m["name"]: m for m in view["models"]}
    assert by["m2"]["default_plan"] and not by["m2"]["default_execute"]
    assert by["m1"]["default_execute"] and not by["m1"]["default_plan"]
    assert store.set_model_role_default("nope", "plan", True) is False


def test_create_disabled_with_a_role_is_refused(tmp_path: Path) -> None:
    from nexus_platform_server.errors import ApiProblem  # type: ignore[attr-defined]

    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    pid = _provider_with_key(store)
    with pytest.raises(ApiProblem):
        routes_models.create_model(
            ModelPayload(name="x", provider_id=pid, upstream_model="x", enabled=False, default_plan=True), request)
