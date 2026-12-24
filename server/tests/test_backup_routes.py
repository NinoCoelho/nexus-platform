"""Admin and new-installation backup routes, up to the boot-time restore."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.backup import boot

PASSWORD = "pw123456"


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
    auth = app.state.platform.auth
    # password confirmations share the login budget; these tests make many of them
    auth.rate_limiter.check = lambda *_a, **_k: None
    auth.create_user("a@x.com", PASSWORD, role="master", plan_id=None)
    auth.create_user("u@x.com", PASSWORD, role="user", plan_id=None)
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(app, email: str = "a@x.com") -> dict:
    token = app.state.platform.auth.login(email, PASSWORD, user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {token}"}


async def _finish(client, url: str, headers: dict) -> dict:
    for _ in range(200):
        job = (await client.get(url, headers=headers)).json()
        if job.get("state") != "running":
            return job
        await asyncio.sleep(0.05)
    raise AssertionError("job did not finish")


async def test_master_only_and_setup_closed(app) -> None:
    async with _client(app) as c:
        user = _h(app, "u@x.com")
        assert (await c.get("/admin/backup", headers=user)).status_code == 403
        assert (await c.post("/admin/backup/run", json={}, headers=user)).status_code == 403
        assert (await c.get("/admin/backup")).status_code == 401
        assert (await c.post("/auth/restore/ssh-key")).status_code == 403
        r = await c.post("/auth/restore/backups", json={"type": "local", "path": "/tmp"})
        assert r.status_code == 403


async def test_secrets_are_write_only(app) -> None:
    async with _client(app) as c:
        h = _h(app)
        body = {"type": "s3", "bucket": "b", "access_key": "AK", "secret_key": "very-secret"}
        r = await c.put("/admin/backup/destinations/cloud", json=body, headers=h)
        assert r.json()["has_secret_key"] is True
        assert "very-secret" not in (await c.get("/admin/backup", headers=h)).text
        r = await c.put(
            "/admin/backup/destinations/cloud", json={**body, "secret_key": ""}, headers=h
        )
        assert r.json()["has_secret_key"] is True
        # a new endpoint must not inherit the stored secret
        moved = {**body, "secret_key": "", "endpoint": "https://other.example"}
        r = await c.put("/admin/backup/destinations/cloud", json=moved, headers=h)
        assert r.json()["has_secret_key"] is False


async def test_sftp_key_is_generated_and_never_returned(app) -> None:
    async with _client(app) as c:
        h = _h(app)
        body = {"type": "sftp", "host": "h.example", "user": "nx", "host_key": "h ssh-ed25519 A"}
        r = await c.put("/admin/backup/destinations/ssh", json=body, headers=h)
        assert r.json()["public_key"].startswith("ssh-ed25519 ")
        assert "private_key" not in r.json() and "PRIVATE" not in r.text


async def test_backup_then_web_restore(app, tmp_path: Path, monkeypatch) -> None:
    reexec_calls: list[bool] = []
    monkeypatch.setattr(boot, "reexec", lambda: reexec_calls.append(True))
    home = Path(app.state.platform.config.data_dir)
    async with _client(app) as c:
        h = _h(app)
        dest = {"type": "local", "path": str(tmp_path / "backups")}
        assert (await c.put("/admin/backup/destinations/disk", json=dest, headers=h)).is_success
        assert (await c.post("/admin/backup/destinations/disk/test", headers=h)).is_success
        bad = await c.post("/admin/backup/kit", json={"password": "nope"}, headers=h)
        assert bad.status_code == 401
        kit = (await c.post("/admin/backup/kit", json={"password": PASSWORD}, headers=h)).json()
        await c.put("/admin/backup/general", json={"instance_name": "prod"}, headers=h)

        assert (await c.post("/admin/backup/run", json={}, headers=h)).is_success
        job = await _finish(c, "/admin/backup/job", h)
        assert job["state"] == "done", job
        history = (await c.get("/admin/backup/destinations/disk/backups", headers=h)).json()
        backup_id = history["backups"][0]["backup_id"]
        assert history["backups"][0]["created_by"] == "a@x.com"
        base = f"/admin/backup/destinations/disk/backups/{backup_id}"
        assert (await c.put(f"{base}/pin", json={"pinned": True}, headers=h)).is_success
        assert (await c.post(f"{base}/verify", headers=h)).is_success
        assert (await _finish(c, "/admin/backup/job", h))["state"] == "done"
        archive = await c.post(f"{base}/download", json={"password": PASSWORD}, headers=h)
        sidecar = await c.get(f"{base}/meta", headers=h)

        app.state.platform.auth.create_user("late@x.com", PASSWORD, "user", None)

        # restore from an upload of the two downloaded files
        files = {"archive": ("a.age", archive.content), "meta": ("m.json", sidecar.content)}
        upload = (await c.post("/admin/backup/upload", files=files, headers=h)).json()
        apply_body = {"password": PASSWORD, "confirm_name": "prod", "pause_schedulers": True}
        early = await c.post("/admin/backup/restore/apply", json=apply_body, headers=h)
        assert early.status_code == 409
        check = {**upload, "kit": kit["kit"]}
        assert (await c.post("/admin/backup/restore/check", json=check, headers=h)).is_success
        job = await _finish(c, "/admin/backup/job", h)
        assert job["state"] == "done", job
        wrong = {**apply_body, "confirm_name": "other"}
        r = await c.post("/admin/backup/restore/apply", json=wrong, headers=h)
        assert r.status_code == 400
        r = await c.post("/admin/backup/restore/apply", json=apply_body, headers=h)
        assert r.json() == {"restarting": True}, r.text
        # nothing else is served once the restore was accepted
        assert (await c.get("/admin/backup", headers=h)).status_code == 503
        assert (await c.get("/healthz")).json()["boot"]
    assert reexec_calls == [True]

    # the "restart": booting applies the staged content before opening the databases
    restarted = create_app(make_config(home))
    report = boot.read_report(home)
    assert report and report["ok"], report
    emails = [restarted.state.platform.store.get_user_by_email(e) for e in ("a@x.com", "late@x.com")]
    assert emails[0] and not emails[1]
    assert boot.schedulers_paused(home)


async def test_new_installation_restores_from_setup(app, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(boot, "reexec", lambda: None)
    backups = str(tmp_path / "backups")
    async with _client(app) as c:
        h = _h(app)
        await c.put(
            "/admin/backup/destinations/disk", json={"type": "local", "path": backups}, headers=h
        )
        kit = (await c.post("/admin/backup/kit", json={"password": PASSWORD}, headers=h)).json()
        await c.put("/admin/backup/general", json={"instance_name": "prod"}, headers=h)
        await c.post("/admin/backup/run", json={}, headers=h)
        assert (await _finish(c, "/admin/backup/job", h))["state"] == "done"

    fresh_home = tmp_path / "fresh"
    fresh = create_app(make_config(fresh_home))
    async with _client(fresh) as c:
        spec = {"type": "local", "path": backups}
        found = (await c.post("/auth/restore/backups", json=spec)).json()
        body = {"spec": spec, "backup_id": found[0]["backup_id"], "kit": kit["kit"]}
        assert (await c.post("/auth/restore/check", json=body)).is_success
        assert (await _finish(c, "/auth/restore/job", {}))["state"] == "done"
        r = await c.post("/auth/restore/apply", json={"confirm_name": "prod"})
        assert r.is_success, r.text
    restored = create_app(make_config(fresh_home))
    assert restored.state.platform.store.count_users() == 2
    user = restored.state.platform.store.get_user_by_email("a@x.com")
    assert Path(user["home_path"]).parent.parent == fresh_home.resolve()
