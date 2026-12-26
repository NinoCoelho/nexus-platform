# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 5 — SharePoint as RAG: extraction, indexing, PERMISSION TRIMMING at
query time, incremental delta, ACL re-read and fail closed (fake Graph)."""

from __future__ import annotations

import asyncio
import datetime as dt
import sqlite3
import time
from pathlib import Path

import httpx
import pytest

from enterprise_fakes import (
    DRIVE, GRAPH, SECRET, SITE, SITE_WEB, FakeDirectory, FakeIdp, FakeSharePoint, bootstrap_master, client, exchange,
    install_transport, make_app, make_docx, make_pdf, make_pptx, make_xlsx, perm_group,
    perm_user, sso,
)
from nexus_platform_server import kb_extract_child
from nexus_platform_server.graph import GraphError
from nexus_platform_server.kb_extractors import ExtractError, extract_markdown
from nexus_platform_server.knowledge import KnowledgeIndex, chunk_text

G_RH = "aaaaaaaa-0000-0000-0000-00000000000a"
G_TI = "bbbbbbbb-0000-0000-0000-00000000000b"
SLUG = "rh-documents"

FERIAS = make_docx([("Heading1", "Manual de Ferias"), ("", "O prazo de ferias é de trinta dias.")])
SALARIOS = make_xlsx([["Cargo", "Salario"], ["Diretor", "99000"]], sheet="Folha")
ESTRATEGIA = make_pptx([["Plano estrategico", "Meta: zebracorno"]])
PUBLICO = make_pdf("Calendario de feriados nacionais")


async def _world(tmp_path: Path, **sp):
    app = make_app(tmp_path, sharepoint={"libraries": ["Documents"], **sp})
    idp, sps = FakeIdp(), FakeSharePoint()
    install_transport(app, idp.handle, sps.handle)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        await m.put("/admin/identity/oidc", json={"client_secret": SECRET})
        await m.put("/admin/identity/sharepoint", json={"client_secret": SECRET})
    return app, idp, sps, master


async def _login(app, idp, oid: str, email: str, groups: list[str]) -> str:
    cb = await sso(app, idp, oid=oid, sub=oid, preferred_username=email, email=email, groups=groups)
    return (await exchange(app, cb)).json()["token"]


def _populate(sps: FakeSharePoint) -> None:
    sps.add("i-ferias", "Ferias.docx", FERIAS, [perm_group(G_RH), perm_user("oid-ana", "ana@corp.com")])
    sps.add("i-folha", "Folha.xlsx", SALARIOS, [perm_user("oid-ana", "ana@corp.com", "owner")], folder="Diretoria")
    sps.add("i-estrategia", "Estrategia.pptx", ESTRATEGIA, [perm_group(G_TI, "write")], folder="Diretoria")
    sps.add("i-feriados", "Feriados.pdf", PUBLICO, [perm_group(G_RH), perm_group(G_TI)])
    # no usable ACL: link to the whole organization + legacy site group
    sps.add("i-link", "Aberto.docx", make_docx([("", "documento zebracorno com link aberto")]),
            [{"roles": ["read"], "link": {"scope": "organization"}, "grantedToV2": {"siteGroup": {"id": "3"}}}])
    sps.add("i-ignorado", "foto.png", b"\x89PNG", [perm_group(G_RH)])


async def _search(app, token: str, q: str) -> set[str]:
    async with client(app, token) as c:
        res = (await c.get("/kb/search", params={"q": q, "limit": 25})).json()["results"]
    return {r["title"] + "|" + r["uri"] for r in res}


def _titles(found: set[str]) -> set[str]:
    return {f.split("|")[0] for f in found}


# --- extratores ---------------------------------------------------------------


def test_sharepoint_extractors_produce_markdown() -> None:
    md = extract_markdown("a.docx", make_docx([("Heading1", "Titulo"), ("", "corpo"), ("ListParagraph", "x")],
                                              table=[["Nome", "Valor"], ["a", "1"]]))
    assert md.startswith("# Titulo") and "corpo" in md and "| Nome | Valor |" in md and "|---|---|" in md
    xl = extract_markdown("a.xlsx", SALARIOS)
    assert "## Folha" in xl and "| Diretor | 99000 |" in xl
    assert "## Slide 1" in extract_markdown("a.pptx", ESTRATEGIA)
    assert "feriados nacionais" in extract_markdown("a.pdf", PUBLICO)
    assert extract_markdown("a.md", b"# t").startswith("# t")
    for bad in ("a.docx", "a.xlsx", "a.pptx", "a.pdf"):
        with pytest.raises(ExtractError):
            extract_markdown(bad, b"isto nao e um arquivo valido")
    with pytest.raises(ExtractError):
        extract_markdown("a.exe", b"MZ")


# --- sync + trimming -----------------------------------------------------------


async def test_sharepoint_sync_indexes_and_trims_by_user_and_group(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    ana = await _login(app, idp, "oid-ana", "ana@corp.com", [])
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    tom = await _login(app, idp, "oid-tom", "tom@corp.com", [G_TI])
    zed = await _login(app, idp, "oid-zed", "zed@corp.com", [])
    _populate(sps)
    async with client(app, master) as m:
        r = await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert r.status_code == 200, r.text
        stats = r.json()["stats"]
    assert stats["indexed"] == 5 and stats["skipped"] == 1  # foto.png ignorada
    assert stats["acl_unresolved"] == 1  # the open link/siteGroup grants nothing

    wide = "ferias feriados diretor zebracorno estrategico trinta"
    # each identity sees EXACTLY what the ACL grants it (named user or group)
    assert _titles(await _search(app, bob, wide)) == {"Manual de Ferias", "Feriados"}
    assert _titles(await _search(app, ana, wide)) == {"Manual de Ferias", "Folha"}
    assert _titles(await _search(app, tom, wide)) == {"Estrategia", "Feriados"}
    # zed (no group/ACL) and master (no Entra identity) see NOTHING
    for tok in (zed, master):
        assert await _search(app, tok, "ferias") == set()
        assert await _search(app, tok, "zebracorno") == set()
        assert await _search(app, tok, "diretor") == set()
    # not even the open-link document shows up for anyone
    for tok in (ana, bob, tom, zed, master):
        assert "Aberto" not in " ".join(await _search(app, tok, "zebracorno link aberto"))

    # direct read: the same rule; identical 404 for denied and nonexistent
    uri = f"kb://sp/{SLUG}/Diretoria/Folha.xlsx"
    async with client(app, ana) as c:
        doc = await c.get("/kb/doc", params={"uri": uri})
        assert doc.status_code == 200 and "| Diretor | 99000 |" in doc.json()["content"]
        assert doc.json()["url"].startswith("https://corp.sharepoint.test/")
    for tok in (bob, tom, zed, master):
        async with client(app, tok) as c:
            denied = await c.get("/kb/doc", params={"uri": uri})
            assert denied.status_code == 404 and "99000" not in denied.text
    # tree/count: each one only counts what they can see
    async with client(app, zed) as c:
        assert (await c.get("/kb/tree")).json()["sharepoint_docs"] == 0
    async with client(app, bob) as c:
        assert (await c.get("/kb/tree")).json()["sharepoint_docs"] == 2  # ferias + feriados


async def test_sharepoint_user_without_entra_identity_never_matches_acl_by_email(tmp_path: Path) -> None:
    """A local (password) account with the same email as the ACL does NOT inherit access: the
    identity only counts when it came from Entra (OIDC login)."""
    from enterprise_fakes import make_user

    app, idp, sps, master = await _world(tmp_path)
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
    local_ana = await make_user(app, master, "ana@corp.com")
    assert await _search(app, local_ana, "ferias") == set()


async def test_sharepoint_delta_incremental_modify_delete_and_unchanged(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        first_downloads = len(sps.downloads)
        assert first_downloads == 5 and sps.delta_requests[0].endswith("/root/delta")
        # 2nd run without changes: uses the saved deltaLink, nothing is downloaded
        r = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert "token=T1" in sps.delta_requests[1] and len(sps.downloads) == first_downloads
        assert r["indexed"] == 0
        # change: ferias edited, feriados deleted, new doc
        sps.modify("i-ferias", make_docx([("Heading1", "Manual de Ferias"), ("", "agora quarenta dias")]),
                   "2026-02-01T00:00:00Z")
        sps.remove("i-feriados")
        sps.add("i-novo", "Beneficios.docx", make_docx([("Heading1", "Beneficios"), ("", "vale refeicao")]),
                [perm_group(G_RH)])
        r = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert "token=T2" in sps.delta_requests[2]
        assert r["indexed"] == 2 and r["removed"] == 1
    assert await _search(app, bob, "trinta") == set()  # old version left the index
    assert any("Ferias" in t for t in await _search(app, bob, "quarenta"))
    assert await _search(app, bob, "feriados nacionais") == set()  # apagado no SharePoint
    assert any("Beneficios" in t for t in await _search(app, bob, "refeicao"))


async def test_sharepoint_delta_410_resync_restarts_from_scratch(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        sps.gone_once = True
        sps.pending = ["i-ferias"]
        r = await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert r.status_code == 200 and not sps.gone_once
    assert sps.delta_requests[-1].endswith("/root/delta")  # restarted without a token


async def test_sharepoint_acl_revocation_without_content_change_is_picked_up(tmp_path: Path) -> None:
    """The delta does not report permission-only changes: the periodic re-read covers it."""
    app, idp, sps, master = await _world(tmp_path, acl_refresh_minutes=1)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    _populate(sps)
    ent = app.state.platform.enterprise
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert await _search(app, bob, "trinta")
        sps.items["i-ferias"]["perms"] = [perm_user("oid-ana", "ana@corp.com")]  # RH lost access
        # within the refresh window: the cached ACL still applies
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert await _search(app, bob, "trinta")
        old = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=5)).isoformat()
        for d in ent.index.docs_for_ns("sp", SLUG):
            ent.index.set_acl(d["id"], ["grp:" + G_RH.lower()], old)  # ages without changing the ACL
        stats = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert stats["acl_refreshed"] >= 1
    assert await _search(app, bob, "trinta") == set()


async def test_sharepoint_fails_closed_when_acl_cannot_be_resolved(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path, acl_refresh_minutes=1)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    sps.add("i-novo", "Novo.docx", make_docx([("Heading1", "Novo"), ("", "conteudo sensivel zebracorno")]),
            [perm_group(G_RH)])
    sps.perm_fail.add("i-novo")  # Graph 500 on /permissions
    ent = app.state.platform.enterprise
    async with client(app, master) as m:
        stats = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert stats["acl_unresolved"] == 1
        assert await _search(app, bob, "zebracorno") == set()  # indexed, but invisible
        assert ent.index.count("sp") == 1
        # the failure goes away: the next run (without a new delta) resolves the ACL and releases it
        sps.perm_fail.clear()
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
    assert any("Novo" in t for t in await _search(app, bob, "zebracorno"))
    # an ACL that stops being resolvable becomes invisible again (does not keep the old one)
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=5)).isoformat()
    for d in ent.index.docs_for_ns("sp", SLUG):
        ent.index.set_acl(d["id"], ["grp:" + G_RH.lower()], old)
    sps.perm_fail.add("i-novo")
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
    assert await _search(app, bob, "zebracorno") == set()


async def test_sharepoint_stale_acl_expires_when_sync_is_dead(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path, acl_max_age_hours=48)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    _populate(sps)
    ent = app.state.platform.enterprise
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
    assert await _search(app, bob, "ferias")
    ancient = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=72)).isoformat()
    for d in ent.index.docs_for_ns("sp", SLUG):
        row = ent.index.find("sp", SLUG, d["path"])
        ent.index.set_acl(row["id"], ["grp:" + G_RH.lower()], ancient)
    assert await _search(app, bob, "ferias") == set()  # stalled sync ⇒ disappears, does not leak


async def test_sharepoint_membership_change_via_directory_sync_applies_on_next_query(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    directory = FakeDirectory()
    install_transport(app, idp.handle, sps.handle, directory.handle)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert await _search(app, bob, "ferias")
        directory.users["oid-bob"] = {"enabled": True, "groups": []}  # left the RH group
        await m.post("/admin/identity/directory-sync")
    assert await _search(app, bob, "ferias") == set()


async def test_sharepoint_token_not_leaked_to_cdn_and_secret_stays_write_only(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        for url in ("/admin/identity", "/admin/sharepoint/status"):
            assert SECRET not in (await m.get(url)).text
    assert sps.cdn_auth_headers and all(h is None for h in sps.cdn_auth_headers)


async def test_sharepoint_admin_status_authorization_and_not_configured(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        st = (await m.get("/admin/sharepoint/status")).json()
        assert st["sync"]["status"] == "ok" and st["sync"]["running"] is False
        assert st["sync"]["stats"]["indexed"] == 5 and st["docs"] == 5
        assert st["drives"][0]["library"] == "Documents" and st["drives"][0]["delta_link"]
    user = await _login(app, idp, "oid-u", "u@corp.com", [])
    async with client(app, user) as u:
        assert (await u.post("/admin/sharepoint/sync")).status_code == 403
        assert (await u.get("/admin/sharepoint/status")).status_code == 403
    # no secret: explicit error + "error" status, nothing indexed
    app2 = make_app(tmp_path / "b", sharepoint={"libraries": ["Documents"]})
    install_transport(app2, FakeIdp().handle, FakeSharePoint().handle)
    m2 = await bootstrap_master(app2)
    async with client(app2, m2) as m:
        r = await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert r.status_code == 503  # 502 would be masked by an edge proxy
        assert (await m.get("/admin/sharepoint/status")).json()["sync"]["status"] == "error"
    with pytest.raises(GraphError):
        await app2.state.platform.enterprise.sharepoint.run()
    assert DRIVE  # usado pelos fakes


# --- site picker, checks and deselection --------------------------------------


async def test_sharepoint_lists_sites_without_personal_ones_and_libraries(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    async with client(app, master) as m:
        listed = (await m.get("/admin/sharepoint/sites")).json()
        assert listed == {"sites": [{"site": SITE, "name": "RH", "url": SITE_WEB}], "truncated": False}
        assert len((await m.get("/admin/sharepoint/sites", params={"q": "rh"})).json()["sites"]) == 1
        libs = (await m.get("/admin/sharepoint/libraries", params={"site": SITE})).json()
        assert [x["id"] for x in libs["libraries"]] == [DRIVE, "drive-x"]
        for bad in ("a.test:/../users", "a.test:/x?y=1", "a.test/users", "a.test:/%2e%2e/users"):
            r = await m.get("/admin/sharepoint/libraries", params={"site": bad})
            assert r.status_code == 422, bad
        assert (await m.put("/admin/identity/sharepoint", json={"sites": ["x/users"]})).status_code == 422
        sps.listing_status = 403
        r = await m.get("/admin/sharepoint/sites")
        assert r.status_code == 409 and "sharepoint_listing_denied" in r.text and "nope" not in r.text


async def test_sharepoint_discovery_routes_are_master_only(tmp_path: Path) -> None:
    app, idp, sps, _master_token = await _world(tmp_path)
    user = await _login(app, idp, "oid-ana", "ana@corp.com", [])
    async with client(app, user) as c:
        assert (await c.get("/admin/sharepoint/sites")).status_code == 403
        assert (await c.get("/admin/sharepoint/libraries", params={"site": SITE})).status_code == 403
        assert (await c.post("/admin/sharepoint/check")).status_code == 403


async def test_sharepoint_deselecting_removes_content_and_reselect_reindexes(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    _populate(sps)
    ent = app.state.platform.enterprise
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync?wait=true")
        assert ent.index.count("sp") > 0
        # another library chosen for this site: the indexed one leaves at once
        await m.put("/admin/identity/sharepoint", json={"site_libraries": {SITE: ["drive-x"]}})
        assert ent.index.count("sp") == 0 and ent.estore.list_drives() == []
        await m.put("/admin/identity/sharepoint", json={"site_libraries": {SITE: [DRIVE]}})
        sps.pending = list(sps.items)
        await m.post("/admin/sharepoint/sync?wait=true")
        assert ent.index.count("sp") > 0
        await m.put("/admin/identity/sharepoint", json={"sites": []})
        assert ent.index.count("sp") == 0 and ent.estore.list_drives() == []


async def test_sharepoint_deselect_during_a_sync_leaves_nothing_behind(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    _populate(sps)
    ent = app.state.platform.enterprise
    real = ent.sharepoint._refresh_acls

    async def deselect_midway(*args, **kwargs):
        async with client(app, master) as m:
            await m.put("/admin/identity/sharepoint", json={"sites": []})
        await real(*args, **kwargs)

    ent.sharepoint._refresh_acls = deselect_midway
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync?wait=true")
    assert ent.index.count("sp") == 0 and ent.estore.list_drives() == []


async def test_sharepoint_save_never_overwrites_the_login_app_secret(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    async with client(app, master) as m:
        r = await m.put("/admin/identity/sharepoint",
                        json={"client_secret_credential": "entra-client-secret", "client_secret": "x"})
        assert r.status_code == 409 and "sharepoint_shared_secret" in r.text
    assert app.state.platform.enterprise.credential_value("entra-client-secret") == SECRET


async def test_sharepoint_check_reports_codes_and_no_secret(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    async with client(app, master) as m:
        r = await m.post("/admin/sharepoint/check")
    assert r.status_code == 200 and SECRET not in r.text
    assert [c["id"] for c in r.json()["checks"]] == ["config", "secret", "consent", "sites"]


# --- the crawl must not stall the gateway --------------------------------------


async def test_sharepoint_stuck_extraction_keeps_the_gateway_responsive(tmp_path: Path, monkeypatch) -> None:
    app, idp, sps, master = await _world(tmp_path)
    sps.add("i-ferias", "Ferias.docx", FERIAS, [perm_group(G_RH)])
    monkeypatch.setattr(kb_extract_child, "_CHILD_ARGS", ("-c", "import time; time.sleep(60)"))
    monkeypatch.setattr(kb_extract_child, "TIMEOUT_SECS", 1.0)
    run = asyncio.create_task(app.state.platform.enterprise.sharepoint.run())
    worst, probes = 0.0, 0
    async with client(app) as c:
        while not run.done():
            started = time.monotonic()
            await asyncio.sleep(0.02)
            assert (await c.get("/healthz")).status_code == 200
            worst, probes = max(worst, time.monotonic() - started), probes + 1
    stats = run.result()
    assert stats["errors"] == 1 and stats["indexed"] == 0
    assert probes > 10 and worst < 0.5
    logged = (app.state.platform.config.data_dir / "logs" / "sharepoint-sync.log").read_text()
    assert "extraction exceeded" in logged and "Ferias" not in logged


async def test_sharepoint_interrupted_crawl_resumes_from_the_last_page(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    sps.add("i-ferias", "Ferias.docx", FERIAS, [perm_group(G_RH)])
    first = sps._delta_page()["value"]
    sps.add("i-feriados", "Feriados.pdf", PUBLICO, [perm_group(G_RH)])
    second = sps._delta_page()["value"]
    base = f"{GRAPH}/drives/{DRIVE}/root/delta"
    seen: list[str] = []
    page2_status = [500]

    def paged(request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if not url.startswith(base):
            return None
        seen.append(url)
        if "skiptoken" not in url:
            return httpx.Response(200, json={"value": first, "@odata.nextLink": f"{base}?skiptoken=2"})
        if page2_status:
            return httpx.Response(page2_status.pop(0), json={})
        return httpx.Response(200, json={"value": second, "@odata.deltaLink": f"{base}?token=end"})

    install_transport(app, idp.handle, paged, sps.handle)
    ent = app.state.platform.enterprise
    with pytest.raises(GraphError):
        await ent.sharepoint.run()
    assert ent.estore.get_drive(DRIVE)["delta_link"] == f"{base}?skiptoken=2"
    seen.clear()
    assert (await ent.sharepoint.run())["indexed"] == 1
    assert seen == [f"{base}?skiptoken=2"] and ent.index.count("sp") == 2
    assert ent.estore.get_drive(DRIVE)["delta_link"] == f"{base}?token=end"

    # an expired page cursor restarts the library from scratch, once
    ent.estore.set_drive_cursor(DRIVE, f"{base}?skiptoken=2")
    page2_status.append(404)
    seen.clear()
    await ent.sharepoint.run()
    assert seen == [f"{base}?skiptoken=2", base, f"{base}?skiptoken=2"]


async def test_sharepoint_scheduled_crawl_waits_after_boot(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    ent = app.state.platform.enterprise
    assert not ent._sharepoint_due()
    ent._started -= 301
    assert ent._sharepoint_due()


def test_sharepoint_extraction_cost_is_bounded() -> None:
    far = make_xlsx([["a"] + [""] * 3000 + ["far"], ["b"]])
    assert len(extract_markdown("a.xlsx", far)) < 200
    giant = "abc;def;ghi\n" * 400_000  # one paragraph, no blank lines
    started = time.monotonic()
    chunks = chunk_text(giant)
    assert time.monotonic() - started < 2 and max(map(len, chunks)) <= 1200
    assert "".join(chunks).replace(" ", "").replace("\n", "") == giant.replace("\n", "")


def test_knowledge_index_recovers_from_orphan_search_rows(tmp_path: Path) -> None:
    db = tmp_path / "knowledge.db"
    idx = KnowledgeIndex(db)
    idx.upsert_doc("sp", "a", "x.txt", "x", "antigo", acl=["upn:a@b"])
    for table in ("kacl", "kchunks", "kdocs"):  # manual cleanup that forgot the FTS table
        idx._c.execute(f"DELETE FROM {table}")
    idx._c.commit()
    with pytest.raises(sqlite3.IntegrityError):
        idx.upsert_doc("sp", "a", "y.txt", "y", "novo", acl=["upn:a@b"])
    assert not idx._c.in_transaction and idx.count("sp") == 0  # rolled back

    healed = KnowledgeIndex(db)
    healed.upsert_doc("sp", "a", "y.txt", "y", "novo", acl=["upn:a@b"])
    assert healed.count("sp") == 1


async def _sync(app, master: str) -> httpx.Response:
    async with client(app, master) as m:
        return await m.post("/admin/sharepoint/sync", params={"wait": "true"})


async def test_sharepoint_file_that_failed_is_retried_without_being_edited(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    ent = app.state.platform.enterprise
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    broken: set[str] = {"i-ferias", "i-bad"}

    def cdn(request: httpx.Request) -> httpx.Response | None:
        url, path = str(request.url), request.url.path
        if url.startswith("https://cdn.test/") and url.rsplit("/", 1)[1] in broken:
            return httpx.Response(503, headers={"retry-after": "0"})
        if path.startswith(f"/v1.0/drives/{DRIVE}/items/") and path.count("/") == 5:  # one item, as Graph returns it
            it = sps.items.get(path.rsplit("/", 1)[1])
            if it is None:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"id": it["id"], "name": it["name"], "file": {}, "size": len(it["data"]),
                                             "lastModifiedDateTime": it["mtime"], "webUrl": it["webUrl"]})
        return None

    install_transport(app, cdn, idp.handle, sps.handle)
    sps.add("i-ferias", "Ferias.docx", FERIAS, [perm_group(G_RH)])
    sps.add("i-bad", "Bad.docx", FERIAS, [perm_group(G_RH)])
    stats = (await _sync(app, master)).json()["stats"]
    assert stats["errors"] == 2 and stats["pending"] == 2 and await _search(app, bob, "ferias") == set()
    broken.discard("i-ferias")  # nobody edits the file: the delta feed stays empty
    stats = (await _sync(app, master)).json()["stats"]
    assert stats["indexed"] == 1 and stats["pending"] == 1
    assert _titles(await _search(app, bob, "ferias")) == {"Manual de Ferias"}
    for _ in range(6):
        await _sync(app, master)
    tried = len(sps.downloads)
    await _sync(app, master)
    assert len(sps.downloads) == tried  # gives up after a few attempts...
    broken.clear()
    sps.modify("i-bad", FERIAS, "2026-02-01T00:00:00Z")  # ...until somebody edits the file
    assert (await _sync(app, master)).json()["stats"]["pending"] == 0
    assert ent.estore.sp_pending_count(DRIVE) == 0


async def test_sharepoint_deleted_pending_file_is_forgotten(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    ent = app.state.platform.enterprise
    ent.estore.sp_pending_add(DRIVE, "gone", "x", fresh=True)
    install_transport(app, lambda r: httpx.Response(404, json={}) if r.url.path.endswith("/items/gone") else None,
                      idp.handle, sps.handle)
    assert (await _sync(app, master)).json()["stats"]["pending"] == 0


async def test_sharepoint_one_bad_site_does_not_stop_the_next(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    bad = "corp.sharepoint.test:/sites/gone"
    async with client(app, master) as m:
        r = await m.put("/admin/identity/sharepoint", json={"sites": [bad, SITE]})
        assert r.status_code == 200, r.text
    install_transport(app, lambda r: httpx.Response(404, json={}) if "/sites/gone" in r.url.path else None,
                      idp.handle, sps.handle)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    sps.add("i-ferias", "Ferias.docx", FERIAS, [perm_group(G_RH)])
    await _sync(app, master)
    assert _titles(await _search(app, bob, "ferias")) == {"Manual de Ferias"}
    async with client(app, master) as m:
        st = (await m.get("/admin/sharepoint/status")).text
    assert "/sites/gone" in st  # the failure names the site
