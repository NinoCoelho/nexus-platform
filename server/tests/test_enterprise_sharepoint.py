# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Fase 5 — SharePoint como RAG: extração, indexação, PERMISSION TRIMMING na
consulta, delta incremental, relitura de ACL e falha fechada (Graph falso)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from enterprise_fakes import (
    DRIVE, SECRET, FakeDirectory, FakeIdp, FakeSharePoint, bootstrap_master, client, exchange,
    install_transport, make_app, make_docx, make_pdf, make_pptx, make_xlsx, perm_group,
    perm_user, sso,
)
from nexus_platform_server.graph import GraphError
from nexus_platform_server.kb_extractors import ExtractError, extract_markdown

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
    # sem ACL utilizável: link para a organização inteira + grupo legado do site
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
    assert stats["acl_unresolved"] == 1  # o link aberto/siteGroup não concede nada

    wide = "ferias feriados diretor zebracorno estrategico trinta"
    # cada identidade enxerga EXATAMENTE o que a ACL lhe concede (usuário nomeado ou grupo)
    assert _titles(await _search(app, bob, wide)) == {"Manual de Ferias", "Feriados"}
    assert _titles(await _search(app, ana, wide)) == {"Manual de Ferias", "Folha"}
    assert _titles(await _search(app, tom, wide)) == {"Estrategia", "Feriados"}
    # zed (nenhum grupo/ACL) e master (sem identidade Entra) não veem NADA
    for tok in (zed, master):
        assert await _search(app, tok, "ferias") == set()
        assert await _search(app, tok, "zebracorno") == set()
        assert await _search(app, tok, "diretor") == set()
    # nem o documento do link aberto aparece para ninguém
    for tok in (ana, bob, tom, zed, master):
        assert "Aberto" not in " ".join(await _search(app, tok, "zebracorno link aberto"))

    # leitura direta: a mesma regra; 404 idêntico para negado e inexistente
    uri = f"kb://sp/{SLUG}/Diretoria/Folha.xlsx"
    async with client(app, ana) as c:
        doc = await c.get("/kb/doc", params={"uri": uri})
        assert doc.status_code == 200 and "| Diretor | 99000 |" in doc.json()["content"]
        assert doc.json()["url"].startswith("https://corp.sharepoint.test/")
    for tok in (bob, tom, zed, master):
        async with client(app, tok) as c:
            denied = await c.get("/kb/doc", params={"uri": uri})
            assert denied.status_code == 404 and "99000" not in denied.text
    # árvore/contagem: cada um só conta o que pode ver
    async with client(app, zed) as c:
        assert (await c.get("/kb/tree")).json()["sharepoint_docs"] == 0
    async with client(app, bob) as c:
        assert (await c.get("/kb/tree")).json()["sharepoint_docs"] == 2  # férias + feriados


async def test_sharepoint_user_without_entra_identity_never_matches_acl_by_email(tmp_path: Path) -> None:
    """Conta local (senha) com e-mail igual ao da ACL NÃO herda acesso: a
    identidade só vale quando veio do Entra (login OIDC)."""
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
        # 2ª execução sem mudanças: usa o deltaLink salvo, nada é baixado
        r = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert "token=T1" in sps.delta_requests[1] and len(sps.downloads) == first_downloads
        assert r["indexed"] == 0
        # mudança: férias editado, feriados apagado, novo doc
        sps.modify("i-ferias", make_docx([("Heading1", "Manual de Ferias"), ("", "agora quarenta dias")]),
                   "2026-02-01T00:00:00Z")
        sps.remove("i-feriados")
        sps.add("i-novo", "Beneficios.docx", make_docx([("Heading1", "Beneficios"), ("", "vale refeicao")]),
                [perm_group(G_RH)])
        r = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert "token=T2" in sps.delta_requests[2]
        assert r["indexed"] == 2 and r["removed"] == 1
    assert await _search(app, bob, "trinta") == set()  # versão antiga saiu do índice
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
    assert sps.delta_requests[-1].endswith("/root/delta")  # recomeçou sem token


async def test_sharepoint_acl_revocation_without_content_change_is_picked_up(tmp_path: Path) -> None:
    """O delta não avisa mudança só de permissão: a relitura periódica cobre."""
    app, idp, sps, master = await _world(tmp_path, acl_refresh_minutes=1)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    _populate(sps)
    ent = app.state.platform.enterprise
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert await _search(app, bob, "trinta")
        sps.items["i-ferias"]["perms"] = [perm_user("oid-ana", "ana@corp.com")]  # RH perdeu acesso
        # dentro da janela de refresh: ainda vale a ACL em cache
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert await _search(app, bob, "trinta")
        old = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=5)).isoformat()
        for d in ent.index.docs_for_ns("sp", SLUG):
            ent.index.set_acl(d["id"], ["grp:" + G_RH.lower()], old)  # envelhece sem mudar a ACL
        stats = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert stats["acl_refreshed"] >= 1
    assert await _search(app, bob, "trinta") == set()


async def test_sharepoint_fails_closed_when_acl_cannot_be_resolved(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path, acl_refresh_minutes=1)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    sps.add("i-novo", "Novo.docx", make_docx([("Heading1", "Novo"), ("", "conteudo sensivel zebracorno")]),
            [perm_group(G_RH)])
    sps.perm_fail.add("i-novo")  # Graph 500 em /permissions
    ent = app.state.platform.enterprise
    async with client(app, master) as m:
        stats = (await m.post("/admin/sharepoint/sync", params={"wait": "true"})).json()["stats"]
        assert stats["acl_unresolved"] == 1
        assert await _search(app, bob, "zebracorno") == set()  # indexado, porém invisível
        assert ent.index.count("sp") == 1
        # a falha some: a próxima execução (sem novo delta) resolve a ACL e libera
        sps.perm_fail.clear()
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
    assert any("Novo" in t for t in await _search(app, bob, "zebracorno"))
    # ACL que deixa de ser resolvível volta a ficar invisível (não mantém a velha)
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
    assert await _search(app, bob, "ferias") == set()  # sync parado ⇒ some, não vaza


async def test_sharepoint_membership_change_via_directory_sync_applies_on_next_query(tmp_path: Path) -> None:
    app, idp, sps, master = await _world(tmp_path)
    directory = FakeDirectory()
    install_transport(app, idp.handle, sps.handle, directory.handle)
    bob = await _login(app, idp, "oid-bob", "bob@corp.com", [G_RH])
    _populate(sps)
    async with client(app, master) as m:
        await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert await _search(app, bob, "ferias")
        directory.users["oid-bob"] = {"enabled": True, "groups": []}  # saiu do grupo RH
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
    # sem segredo: erro explícito + status "error", nada indexado
    app2 = make_app(tmp_path / "b", sharepoint={"libraries": ["Documents"]})
    install_transport(app2, FakeIdp().handle, FakeSharePoint().handle)
    m2 = await bootstrap_master(app2)
    async with client(app2, m2) as m:
        r = await m.post("/admin/sharepoint/sync", params={"wait": "true"})
        assert r.status_code == 502
        assert (await m.get("/admin/sharepoint/status")).json()["sync"]["status"] == "error"
    with pytest.raises(GraphError):
        await app2.state.platform.enterprise.sharepoint.run()
    assert DRIVE  # usado pelos fakes
