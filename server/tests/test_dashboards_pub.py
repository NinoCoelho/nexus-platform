# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dashboards publicados: ingestão pelo worker (token de instância) + ACL de leitura."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import routes_dashboards as rd
from nexus_platform_server.app import create_app

SLUG = "vendas-a1b2c3"


@pytest.fixture(autouse=True)
def _reset_rate():
    rd._public_hits.clear()
    yield


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    p.store.create_plan("dash", "Dash", None, 25, 0, 20, "pool", json.dumps({"can_dashboards": True}))
    p.store.create_plan("other", "Outro", None, 25, 0, 20, "pool", "{}")
    p.store.create_plan("nodash", "Sem", None, 25, 0, 20, "pool", "{}")
    users = {
        "owner": p.auth.create_user("o@x.com", "pw123456", role="user", plan_id="dash"),
        "owner2": p.auth.create_user("o2@x.com", "pw123456", role="user", plan_id="dash"),
        "ingroup": p.auth.create_user("g@x.com", "pw123456", role="user", plan_id="dash"),
        "outgroup": p.auth.create_user("n@x.com", "pw123456", role="user", plan_id="other"),
        "listed": p.auth.create_user("l@x.com", "pw123456", role="user", plan_id="other"),
        "master": p.auth.create_user("m@x.com", "pw123456", role="master", plan_id=None),
        "nodash": p.auth.create_user("nd@x.com", "pw123456", role="user", plan_id="nodash"),
    }
    app.state.users = {k: str(v["id"]) for k, v in users.items()}
    for name, u in app.state.users.items():  # worker fake por usuário
        p.supervisor._workers[u] = SimpleNamespace(
            token=f"inst-{name}", user_id=u, proc=SimpleNamespace(poll=lambda: None)
        )
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _w(name: str) -> dict:
    return {"Authorization": f"Bearer inst-{name}"}


def _login(app, email: str) -> dict:
    tok = app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {tok}"}


def _snap(mode="public", groups=(), users=(), title="Vendas", updated="2026-12-18T10:00:00+00:00"):
    return {
        "version": 1, "slug": SLUG, "title": title, "updated_at": updated, "branding": None,
        "access": {"mode": mode, "groups": list(groups), "users": list(users)},
        "widgets": [{"id": "w1", "type": "kpi", "title": "T", "x": 0, "y": 0, "w": 2, "h": 2,
                     "data": {"value": 1}, "error": None}],
    }


async def _put(c, snap, who="owner", slug=SLUG):
    return await c.put(f"/dashboards-pub/{slug}", json=snap, headers=_w(who))


async def test_public_reads_without_auth_and_no_store(app) -> None:
    async with _client(app) as c:
        assert (await _put(c, _snap("public", groups=["x"], users=["y"]))).status_code == 200
        r = await c.get(f"/dashboards-pub/{SLUG}")
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        body = r.json()
        assert body["updated_at"] == "2026-12-18T10:00:00+00:00"
        assert body["access"] == {"mode": "public"}  # não vaza grupos/usuários
        assert body["widgets"][0]["id"] == "w1"
        v = await c.get(f"/dashboards-pub/{SLUG}/version")
        assert v.json()["version"] == 1 and v.headers["cache-control"] == "no-store"
        page = await c.get(f"/d/{SLUG}")
        assert page.status_code == 200 and "spa" in page.text


async def test_restricted_acl(app) -> None:
    uid = app.state.users
    async with _client(app) as c:
        await _put(c, _snap("restricted", groups=["dash"], users=[uid["listed"]]))
        url = f"/dashboards-pub/{SLUG}"
        assert (await c.get(url)).status_code == 401  # sem sessão: SPA redireciona ao login
        assert (await c.get(url, headers=_login(app, "g@x.com"))).status_code == 200  # grupo ok
        assert (await c.get(url, headers=_login(app, "n@x.com"))).status_code == 403  # grupo negado
        assert (await c.get(url, headers=_login(app, "l@x.com"))).status_code == 200  # usuário ok
        assert (await c.get(url, headers=_login(app, "nd@x.com"))).status_code == 403
        assert (await c.get(url, headers=_login(app, "o@x.com"))).status_code == 200  # dono
        assert (await c.get(url, headers=_login(app, "m@x.com"))).status_code == 200  # master
        assert (await c.get(url + "/version", headers=_login(app, "n@x.com"))).status_code == 403


async def test_private_and_unpublished_are_404(app) -> None:
    async with _client(app) as c:
        assert (await c.get(f"/dashboards-pub/{SLUG}")).status_code == 404  # inexistente
        await _put(c, _snap("private"))
        assert (await c.get(f"/dashboards-pub/{SLUG}")).status_code == 404
        assert (await c.get(f"/dashboards-pub/{SLUG}", headers=_login(app, "o@x.com"))).status_code == 404
        await _put(c, _snap("public"))
        assert (await c.get(f"/dashboards-pub/{SLUG}")).status_code == 200
        d = await c.delete(f"/dashboards-pub/{SLUG}", headers=_w("owner"))
        assert d.status_code == 200
        assert (await c.get(f"/dashboards-pub/{SLUG}")).status_code == 404
        assert (await c.get(f"/dashboards-pub/{SLUG}/version")).status_code == 404


async def test_slug_owned_and_permanent(app) -> None:
    async with _client(app) as c:
        r1 = await _put(c, _snap("public"))
        assert r1.json()["version"] == 1
        assert (await _put(c, _snap("public", title="Novo"))).json()["version"] == 2
        assert (await _put(c, _snap("public"), who="owner2")).status_code == 409
        # despublicar não libera o slug
        assert (await c.delete(f"/dashboards-pub/{SLUG}", headers=_w("owner"))).status_code == 200
        assert (await _put(c, _snap("public"), who="owner2")).status_code == 409
        assert (await c.delete(f"/dashboards-pub/{SLUG}", headers=_w("owner2"))).status_code == 403
        # dono republica: mesmo slug, version continua incrementando
        r = await _put(c, _snap("public"))
        assert r.status_code == 200 and r.json()["version"] == 4
        assert (await c.get(f"/dashboards-pub/{SLUG}")).json()["version"] == 4


async def test_updated_at_and_branding(app) -> None:
    app.state.platform.store.set_global_setting("branding", {"name": "Acme", "color": "#123456"})
    async with _client(app) as c:
        await _put(c, _snap("public", updated="2026-12-18T10:00:00+00:00"))
        await _put(c, _snap("public", updated="2026-12-18T11:30:00+00:00"))
        body = (await c.get(f"/dashboards-pub/{SLUG}")).json()
        assert body["updated_at"] == "2026-12-18T11:30:00+00:00"
        assert body["branding"] == {"name": "Acme", "color": "#123456"}


async def test_ingestion_requires_flag_and_worker_token(app) -> None:
    async with _client(app) as c:
        assert (await _put(c, _snap(), who="nodash")).status_code == 403
        assert (await c.put(f"/dashboards-pub/{SLUG}", json=_snap())).status_code == 401
        # JWT de usuário NÃO ingere: só o token de instância do worker
        r = await c.put(f"/dashboards-pub/{SLUG}", json=_snap(), headers=_login(app, "o@x.com"))
        assert r.status_code == 401
        assert (await c.delete(f"/dashboards-pub/{SLUG}", headers=_w("nodash"))).status_code == 403
        bad = await c.put(f"/dashboards-pub/{SLUG}", json={"widgets": 1}, headers=_w("owner"))
        assert bad.status_code == 422
        assert (await _put(c, _snap(), slug="Bad Slug")).status_code in (404, 422)


async def _collect(c, url, headers=None) -> str:
    async with c.stream("GET", url, headers=headers or {}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        return "".join([chunk async for chunk in r.aiter_text()])


async def _wait_subs(slug, n=1):
    import asyncio
    for _ in range(200):
        if len(rd._subs.get(slug, ())) >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no SSE subscriber")


async def test_sse_events_after_put_and_unpublish(app) -> None:
    import asyncio
    async with _client(app) as c:
        await _put(c, _snap("public"))
        task = asyncio.create_task(_collect(c, f"/dashboards-pub/{SLUG}/events"))
        await _wait_subs(SLUG)
        assert (await _put(c, _snap("public", title="Novo"))).json()["version"] == 2
        assert (await c.delete(f"/dashboards-pub/{SLUG}", headers=_w("owner"))).status_code == 200
        body = await asyncio.wait_for(task, 5)
    assert 'event: hello\ndata: {"version": 1}' in body
    assert 'event: version\ndata: {"version": 2}' in body
    assert "event: unpublished" in body
    assert SLUG not in rd._subs and not rd._sse_ip  # limpeza


async def test_sse_acl(app) -> None:
    import asyncio
    url = f"/dashboards-pub/{SLUG}/events"
    async with _client(app) as c:
        assert (await c.get(url)).status_code == 404  # inexistente
        await _put(c, _snap("private"))
        assert (await c.get(url)).status_code == 404
        await _put(c, _snap("restricted", groups=["dash"]))
        assert (await c.get(url)).status_code == 401
        assert (await c.get(url, headers=_login(app, "n@x.com"))).status_code == 403
        task = asyncio.create_task(_collect(c, url, _login(app, "g@x.com")))
        await _wait_subs(SLUG)
        await _put(c, _snap("private"))  # vira privado: leitores recebem unpublished
        assert "event: unpublished" in await asyncio.wait_for(task, 5)


async def test_sse_connection_limit(app, monkeypatch) -> None:
    import asyncio
    monkeypatch.setattr(rd, "_SSE_PER_SLUG", 1)
    url = f"/dashboards-pub/{SLUG}/events"
    async with _client(app) as c:
        await _put(c, _snap("public"))
        task = asyncio.create_task(_collect(c, url))
        await _wait_subs(SLUG)
        assert (await c.get(url)).status_code == 429
        await c.delete(f"/dashboards-pub/{SLUG}", headers=_w("owner"))
        await asyncio.wait_for(task, 5)
