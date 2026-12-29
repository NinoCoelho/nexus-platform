"""APNs sender and turn pushes, against a fake APNs transport."""

import json
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from nexus_platform_server.db import PlatformStore
from nexus_platform_server.push_apns import (
    ApnsConfig,
    ApnsSender,
    NullPushSender,
    build_sender,
)
from nexus_platform_server.push_turns import TurnEvent, dispatch
from nexus_platform_server.routes_devices import ensure_schema, forget_token, list_watches

PHONE, TABLET, ACTIVITY = "a" * 64, "b" * 64, "c" * 64
KEY = ec.generate_private_key(ec.SECP256R1())
PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
CONFIG = ApnsConfig(key_path="/x.p8", key_id="KEY123", team_id="TEAM123")


def _setup(tmp_path, dead: set[str] | None = None):
    store = PlatformStore(tmp_path / "platform.db")
    ensure_schema(store)
    with store.write_lock:
        for token, ref, env in ((PHONE, "phone", "sandbox"), (TABLET, "tablet", "production")):
            store._conn.execute(
                "INSERT INTO push_devices VALUES(?,?,?,?,?,?,?,?)",
                (token, "u1", "ios", "", env, "2026", "2026", ref),
            )
        store._conn.execute(
            "INSERT INTO push_watches VALUES(?,?,?,?,?,?)",
            ("u1", "phone", "s1", ACTIVITY, "sandbox", "9999"),
        )
        store._conn.commit()
    seen: list[httpx.Request] = []

    def apns(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.rsplit("/", 1)[-1] in (dead or set()):
            return httpx.Response(410, json={"reason": "Unregistered"})
        return httpx.Response(200)

    sender = ApnsSender(
        CONFIG, PEM, on_dead_token=lambda t: forget_token(store, t),
        client=httpx.AsyncClient(transport=httpx.MockTransport(apns)),
    )
    return SimpleNamespace(store=store, push_sender=sender), seen


async def test_tool_update_only_touches_the_activity(tmp_path) -> None:
    platform, seen = _setup(tmp_path)
    assert await dispatch(platform, "u1", TurnEvent(kind="tool", session_id="s1", tool="terminal")) == 1
    req = seen[0]
    assert req.url.host == "api.sandbox.push.apple.com"
    assert req.headers["apns-push-type"] == "liveactivity"
    assert req.headers["apns-topic"] == "br.com.opex.nexus-platform.push-type.liveactivity"
    assert req.headers["apns-priority"] == "5"
    aps = json.loads(req.content)["aps"]
    assert aps["event"] == "update"
    assert aps["content-state"] == {"status": "running", "tool": "terminal"}
    token = req.headers["authorization"].removeprefix("bearer ")
    assert jwt.get_unverified_header(token)["kid"] == "KEY123"
    assert jwt.decode(token, KEY.public_key(), algorithms=["ES256"])["iss"] == "TEAM123"


async def test_finished_ends_activity_alerts_only_the_watcher_and_drops_watch(tmp_path) -> None:
    platform, seen = _setup(tmp_path)
    await dispatch(platform, "u1", TurnEvent(kind="finished", session_id="s1", bot_id="p1"))
    assert [r.url.path.rsplit("/", 1)[-1] for r in seen] == [ACTIVITY, PHONE]
    assert json.loads(seen[0].content)["aps"]["event"] == "end"
    alert = json.loads(seen[1].content)
    assert alert["aps"]["alert"] == {
        "title-loc-key": "push.finished.title", "loc-key": "push.finished.body"}
    assert (alert["session_id"], alert["bot_id"], alert["server_ref"]) == ("s1", "p1", "phone")
    assert list_watches(platform.store, "u1", "s1") == []


async def test_needs_input_alerts_every_device(tmp_path) -> None:
    platform, seen = _setup(tmp_path)
    await dispatch(platform, "u1", TurnEvent(kind="needs_input", session_id="s1"))
    assert {r.url.path.rsplit("/", 1)[-1] for r in seen} == {ACTIVITY, PHONE, TABLET}


async def test_unwatched_session_finishes_silently(tmp_path) -> None:
    platform, seen = _setup(tmp_path)
    assert await dispatch(platform, "u1", TurnEvent(kind="finished", session_id="other")) == 0
    assert seen == []


async def test_dead_token_is_forgotten(tmp_path) -> None:
    platform, _ = _setup(tmp_path, dead={ACTIVITY, TABLET})
    await dispatch(platform, "u1", TurnEvent(kind="needs_input", session_id="s1"))
    assert list_watches(platform.store, "u1", "s1")[0]["activity_token"] == ""
    left = platform.store._conn.execute("SELECT token FROM push_devices").fetchall()
    assert [r[0] for r in left] == [PHONE]


async def test_disabled_sender_sends_nothing_but_clears_the_watch(tmp_path) -> None:
    platform, seen = _setup(tmp_path)
    platform.push_sender = NullPushSender()
    assert await dispatch(platform, "u1", TurnEvent(kind="finished", session_id="s1")) == 0
    assert seen == [] and list_watches(platform.store, "u1", "s1") == []


@pytest.mark.parametrize("raw", [{}, {"push": {"apns": {"key_id": "K"}}}])
def test_incomplete_config_leaves_push_off(raw) -> None:
    assert not build_sender(ApnsConfig.from_toml(raw), on_dead_token=lambda _t: None).enabled


def test_missing_key_file_leaves_push_off(tmp_path) -> None:
    config = ApnsConfig(key_path=str(tmp_path / "no.p8"), key_id="K", team_id="T")
    assert not build_sender(config, on_dead_token=lambda _t: None).enabled
