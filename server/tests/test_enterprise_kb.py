# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 5 — global KB: write by role, read by group grant, FTS index,
kb:// citation and NEGATIVE authorization (never leak to those without a grant)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from enterprise_fakes import bootstrap_master, client, make_app, make_user

POLICY = "# Vacation Policy\n\nEmployees are entitled to 30 days of vacation after 12 months.\n"
SECRET_DOC = "# Payroll\n\nThe director's salary is confidential: zebracorno.\n"


async def _world(tmp_path: Path):
    app = make_app(tmp_path)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        rh = (await m.post("/admin/plans", json={"name": "rh", "quota_monthly_usd": 5.0})).json()
        ti = (await m.post("/admin/plans", json={"name": "ti", "quota_monthly_usd": 5.0})).json()
    tokens = {
        "rh": await make_user(app, master, "rh@corp.com", rh["id"]),
        "ti": await make_user(app, master, "ti@corp.com", ti["id"]),
        "editor": await make_user(app, master, "ed@corp.com", ti["id"]),
    }
    async with client(app, master) as m:
        users = {u["email"]: u["id"] for u in (await m.get("/admin/users")).json()}
        assert (await m.put(f"/admin/users/{users['ed@corp.com']}/role",
                            json={"role": "kb-editor"})).status_code == 200
    return app, master, tokens, rh, ti


async def _seed(app, master, rh_id: str) -> None:
    async with client(app, master) as m:
        assert (await m.post("/kb/spaces", json={"name": "rh"})).status_code == 200
        assert (await m.post("/kb/spaces", json={"name": "publico"})).status_code == 200
        for space, path, body in (
            ("rh", "politicas/ferias.md", POLICY),
            ("rh", "folha.md", SECRET_DOC),
            ("publico", "boas-vindas.md", "# Welcome\n\nWelcome to the company, see the vacation info.\n"),
        ):
            r = await m.put("/kb/doc", json={"space": space, "path": path, "content": body})
            assert r.status_code == 200, r.text
        assert (await m.put("/kb/spaces/rh/grants", json={"subjects": [rh_id]})).status_code == 200
        assert (await m.put("/kb/spaces/publico/grants", json={"subjects": ["*"]})).status_code == 200


async def test_kb_write_requires_editor_or_master(tmp_path: Path) -> None:
    app, master, tokens, rh, _ = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    body = {"space": "rh", "path": "x.md", "content": "# x"}
    async with client(app, tokens["rh"]) as u:  # regular user, SAME group with a read grant
        assert (await u.put("/kb/doc", json=body)).status_code == 403
        assert (await u.post("/kb/spaces", json={"name": "novo"})).status_code == 403
        assert (await u.delete("/kb/doc", params={"uri": "kb://rh/folha.md"})).status_code == 403
        assert (await u.put("/kb/spaces/rh/grants", json={"subjects": ["*"]})).status_code == 403
        assert (await u.delete("/kb/spaces/rh")).status_code == 403
    async with client(app) as anon:
        assert (await anon.get("/kb/tree")).status_code == 401
        assert (await anon.put("/kb/doc", json=body)).status_code == 401
    async with client(app, tokens["editor"]) as e:  # kb-editor writes and reads everything...
        assert (await e.put("/kb/doc", json=body)).status_code == 200
        assert (await e.get("/kb/doc", params={"uri": "kb://rh/folha.md"})).status_code == 200
        # ...but does NOT manage grants or delete spaces (master only)
        assert (await e.put("/kb/spaces/rh/grants", json={"subjects": ["*"]})).status_code == 403
        assert (await e.delete("/kb/spaces/rh")).status_code == 403


async def test_kb_read_by_group_grant_positive_and_negative(tmp_path: Path) -> None:
    app, master, tokens, rh, ti = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    # POSITIVE: the rh group reads the rh space and the public one
    async with client(app, tokens["rh"]) as u:
        tree = (await u.get("/kb/tree")).json()
        assert {s["space"] for s in tree["spaces"]} == {"rh", "publico"}
        assert tree["can_write"] is False
        hit = (await u.get("/kb/search", params={"q": "vacation"})).json()["results"]
        assert {h["uri"] for h in hit} == {"kb://rh/politicas/ferias.md", "kb://publico/boas-vindas.md"}
        doc = (await u.get("/kb/doc", params={"uri": "kb://rh/politicas/ferias.md"})).json()
        assert "30 days" in doc["content"] and doc["title"] == "Vacation Policy"
    # NEGATIVE: the ti group (no grant) does not see the rh space on ANY surface
    async with client(app, tokens["ti"]) as u:
        tree = (await u.get("/kb/tree")).json()
        assert {s["space"] for s in tree["spaces"]} == {"publico"}
        res = (await u.get("/kb/search", params={"q": "zebracorno"})).json()["results"]
        assert res == []
        res = (await u.get("/kb/search", params={"q": "vacation"})).json()["results"]
        assert {h["uri"] for h in res} == {"kb://publico/boas-vindas.md"}
        denied = await u.get("/kb/doc", params={"uri": "kb://rh/folha.md"})
        missing = await u.get("/kb/doc", params={"uri": "kb://rh/does-not-exist.md"})
        assert denied.status_code == 404 and missing.status_code == 404
        assert denied.json() == missing.json()  # doesn't even leak existence
        assert "zebracorno" not in denied.text
    # revoking the grant removes access immediately (no cache)
    async with client(app, master) as m:
        await m.put("/kb/spaces/rh/grants", json={"subjects": []})
    async with client(app, tokens["rh"]) as u:
        assert (await u.get("/kb/doc", params={"uri": "kb://rh/folha.md"})).status_code == 404
        assert (await u.get("/kb/search", params={"q": "zebracorno"})).json()["results"] == []


async def test_kb_space_without_grants_is_invisible_to_regular_users(tmp_path: Path) -> None:
    app, master, tokens, _, _ = await _world(tmp_path)
    async with client(app, master) as m:
        await m.post("/kb/spaces", json={"name": "board"})
        await m.put("/kb/doc", json={"space": "board", "path": "a.md", "content": "# A\n\nzebracorno"})
    for who in ("rh", "ti"):
        async with client(app, tokens[who]) as u:
            assert (await u.get("/kb/tree")).json()["spaces"] == []
            assert (await u.get("/kb/search", params={"q": "zebracorno"})).json()["results"] == []


async def test_kb_grants_reject_unknown_group_and_bad_names(tmp_path: Path) -> None:
    app, master, *_ = await _world(tmp_path)
    async with client(app, master) as m:
        await m.post("/kb/spaces", json={"name": "rh"})
        assert (await m.put("/kb/spaces/rh/grants", json={"subjects": ["plan-inexistente"]})).status_code == 404
        assert (await m.post("/kb/spaces", json={"name": "../x"})).status_code == 400
        assert (await m.post("/kb/spaces", json={"name": "sp"})).status_code == 400  # reserved


@pytest.mark.parametrize("path", ["../outside.md", "/etc/passwd.md", "a/../../b.md", "a\\b.md", "no-ext.txt", "a//b.md", ""])
async def test_kb_path_traversal_rejected(tmp_path: Path, path: str) -> None:
    app, master, *_ = await _world(tmp_path)
    async with client(app, master) as m:
        await m.post("/kb/spaces", json={"name": "rh"})
        r = await m.put("/kb/doc", json={"space": "rh", "path": path, "content": "# x"})
        assert r.status_code == 400, (path, r.text)
    assert not (tmp_path / "platform" / "outside.md").exists()


async def test_kb_index_follows_edit_delete_and_disk_reindex(tmp_path: Path) -> None:
    app, master, tokens, rh, _ = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        await m.put("/kb/doc", json={"space": "rh", "path": "politicas/ferias.md",
                                     "content": "# Vacation Policy\n\nNow it is 20 working days."})
        assert (await m.get("/kb/search", params={"q": "months"})).json()["results"] == []
        r = (await m.get("/kb/search", params={"q": "20 working"})).json()["results"]
        assert r and r[0]["uri"] == "kb://rh/politicas/ferias.md" and "[" in r[0]["snippet"]
        # search by title (hybrid) and by prefix
        assert (await m.get("/kb/search", params={"q": "vacation policy"})).json()["results"]
        assert (await m.get("/kb/search", params={"q": "vaca"})).json()["results"]
        await m.delete("/kb/doc", params={"uri": "kb://rh/politicas/ferias.md"})
        assert (await m.get("/kb/search", params={"q": "20 working"})).json()["results"] == []
    # the disk is the truth: a file created "outside" enters the boot reindex
    kb_root = tmp_path / "platform" / "kb" / "rh"
    (kb_root / "novo.md").write_text("# New\n\nexternal-content-xyz", encoding="utf-8")
    (kb_root / "folha.md").unlink()
    ent = app.state.platform.enterprise
    stats = ent.kb.reindex_all()
    assert stats["indexed"] == 1 and stats["removed"] == 1
    async with client(app, master) as m:
        assert (await m.get("/kb/search", params={"q": "conteudo-externo-xyz"})).json()["results"]
        assert (await m.get("/kb/search", params={"q": "zebracorno"})).json()["results"] == []


async def test_kb_delete_space_removes_files_index_and_grants(tmp_path: Path) -> None:
    app, master, tokens, rh, _ = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        assert (await m.delete("/kb/spaces/rh")).status_code == 200
        assert (await m.get("/kb/search", params={"q": "zebracorno"})).json()["results"] == []
        assert "rh" not in (await m.get("/kb/grants")).json()["grants"]
    assert not (tmp_path / "platform" / "kb" / "rh").exists()


async def test_kb_state_dir_is_platform_never_dot_nexus(tmp_path: Path) -> None:
    app, master, *_ = await _world(tmp_path)
    async with client(app, master) as m:
        await m.post("/kb/spaces", json={"name": "rh"})
    root = app.state.platform.enterprise.kb.root
    assert str(root).startswith(str(tmp_path / "platform"))
    assert ".nexus/" not in str(root) and not str(root).endswith(".nexus")


async def test_kb_doc_size_limit(tmp_path: Path) -> None:
    app, master, *_ = await _world(tmp_path)
    async with client(app, master) as m:
        await m.post("/kb/spaces", json={"name": "rh"})
        r = await m.put("/kb/doc", json={"space": "rh", "path": "giant.md", "content": "x" * (600 * 1024)})
        assert r.status_code == 413


# --- worker: kb_search / kb_read via gateway --------------------------------


def _fake_instances(app, mapping: dict[str, str]) -> None:
    sup = app.state.platform.supervisor
    sup.get_by_token = lambda tok: SimpleNamespace(user_id=mapping[tok]) if tok in mapping else None


async def test_kb_internal_worker_endpoints_enforce_the_owners_grants(tmp_path: Path) -> None:
    app, master, tokens, rh, ti = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        users = {u["email"]: u["id"] for u in (await m.get("/admin/users")).json()}
    _fake_instances(app, {"tok-rh": users["rh@corp.com"], "tok-ti": users["ti@corp.com"]})
    async with client(app) as w:
        no_tok = await w.post("/internal/kb/search", json={"query": "vacation"})
        bad = await w.post("/internal/kb/search", json={"query": "x"}, headers={"Authorization": "Bearer nope"})
        assert no_tok.status_code == 401 and bad.status_code == 401
        h_rh, h_ti = {"Authorization": "Bearer tok-rh"}, {"Authorization": "Bearer tok-ti"}
        ok = (await w.post("/internal/kb/search", json={"query": "zebracorno"}, headers=h_rh)).json()
        assert ok["ok"] and ok["results"][0]["uri"] == "kb://rh/folha.md"
        none = (await w.post("/internal/kb/search", json={"query": "zebracorno"}, headers=h_ti)).json()
        assert none["results"] == []
        r = await w.post("/internal/kb/read", json={"uri": "kb://rh/folha.md"}, headers=h_ti)
        assert r.status_code == 404 and "zebracorno" not in r.text
        r = await w.post("/internal/kb/read", json={"uri": "kb://rh/folha.md"}, headers=h_rh)
        assert r.status_code == 200 and "zebracorno" in r.json()["content"]


async def test_kb_worker_tools_return_citations_and_hide_denied_docs(tmp_path: Path, monkeypatch) -> None:
    from nexus_platform_worker import kb_tools

    app, master, tokens, rh, ti = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        users = {u["email"]: u["id"] for u in (await m.get("/admin/users")).json()}
    _fake_instances(app, {"tok-rh": users["rh@corp.com"], "tok-ti": users["ti@corp.com"]})
    real = httpx.AsyncClient

    def via_app(**kw):
        return real(transport=httpx.ASGITransport(app=app), base_url="http://gw.test")

    monkeypatch.setattr(kb_tools.httpx, "AsyncClient", via_app)
    search = kb_tools.make_search("http://gw.test", "tok-rh")
    out = json.loads(await search({"query": "vacation"}))
    assert out["ok"] and any(r["cite_as"] == "[Vacation Policy](kb://rh/politicas/ferias.md)" for r in out["results"])
    read = kb_tools.make_read("http://gw.test", "tok-rh")
    doc = json.loads(await read({"uri": "kb://rh/politicas/ferias.md"}))
    assert doc["ok"] and "30 days" in doc["content"] and doc["cite_as"].endswith("(kb://rh/politicas/ferias.md)")
    # no grant: same answer as "does not exist"
    read_ti = kb_tools.make_read("http://gw.test", "tok-ti")
    denied = json.loads(await read_ti({"uri": "kb://rh/folha.md"}))
    assert denied["ok"] is False and "zebracorno" not in json.dumps(denied)
    assert json.loads(await kb_tools.make_read("http://gw.test", "tok-ti")({"uri": "http://x"}))["ok"] is False


async def test_kb_disabled_account_loses_access_immediately(tmp_path: Path) -> None:
    app, master, tokens, rh, _ = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        users = {u["email"]: u["id"] for u in (await m.get("/admin/users")).json()}
        await m.post(f"/admin/users/{users['rh@corp.com']}/status", json={"status": "disabled"})
    async with client(app, tokens["rh"]) as u:
        assert (await u.get("/kb/tree")).status_code == 401
    _fake_instances(app, {"tok": users["rh@corp.com"]})
    async with client(app) as w:
        r = await w.post("/internal/kb/search", json={"query": "vacation"}, headers={"Authorization": "Bearer tok"})
        assert r.status_code == 403


async def test_kb_tools_wanted_only_with_content(tmp_path: Path) -> None:
    from nexus_platform_server.enterprise_store import kb_tools_wanted

    app = make_app(tmp_path / "x", sharepoint={"enabled": False})
    platform = app.state.platform
    assert kb_tools_wanted(platform.config, platform.store) is False  # nothing to query
    platform.enterprise.kb.create_space("rh")
    assert kb_tools_wanted(platform.config, platform.store) is True


def test_kb_worker_registers_read_tools_and_propose_only() -> None:
    from nexus_platform_worker.kb_tools import register_kb_tools

    class Registry:
        def __init__(self) -> None:
            self.handlers: dict = {}

        def has(self, name: str) -> bool:
            return name in self.handlers

        def register(self, handler) -> None:
            self.handlers[handler.tool.name] = handler

    reg = Registry()
    assert register_kb_tools(reg, gateway_url="http://gw", instance_token="t") is True
    assert set(reg.handlers) == {"kb_search", "kb_read", "kb_propose"}  # writes only via proposal (no publishing)
    assert register_kb_tools(reg, gateway_url="http://gw", instance_token="t") is False  # idempotent
    assert register_kb_tools(Registry(), gateway_url="", instance_token="t") is False


async def test_kb_propose_is_inert_until_a_human_approves(tmp_path: Path, monkeypatch) -> None:
    from nexus_platform_worker import kb_tools

    app, master, tokens, rh, ti = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        users = {u["email"]: u["id"] for u in (await m.get("/admin/users")).json()}
    _fake_instances(app, {"tok-ti": users["ti@corp.com"]})
    real = httpx.AsyncClient
    monkeypatch.setattr(
        kb_tools.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.ASGITransport(app=app), base_url="http://gw.test"),
    )
    propose = kb_tools.make_propose("http://gw.test", "tok-ti")
    doc = "# VPN Guide\n\nUse the corporate client: narval42.\n"
    out = json.loads(await propose({"space": "publico", "path": "ti/vpn.md", "content": doc, "reason": "FAQ"}))
    assert out["ok"] and out["status"] == "pending"
    pid = out["proposal_id"]
    bad = json.loads(await propose({"space": "publico", "path": "../x.md", "content": doc}))
    assert bad["ok"] is False  # invalid input is refused at the gateway
    monkeypatch.undo()  # httpx is global: the clients below need the real AsyncClient
    # nothing published yet: neither in search nor on disk
    async with client(app, tokens["ti"]) as u:
        assert (await u.get("/kb/search", params={"q": "narval42"})).json()["results"] == []
        assert (await u.get("/kb/proposals")).status_code == 403  # a regular user does not review
        assert (await u.post(f"/kb/proposals/{pid}/approve", json={})).status_code == 403
    async with client(app, tokens["editor"]) as e:
        lst = (await e.get("/kb/proposals")).json()["proposals"]
        assert [p["id"] for p in lst] == [pid] and lst[0]["exists"] is False and lst[0]["user_email"] == "ti@corp.com"
        assert (await e.get("/kb/proposals/count")).json() == {"pending": 1}
        r = await e.post(f"/kb/proposals/{pid}/approve", json={})
        assert r.status_code == 200, r.text
        assert (await e.post(f"/kb/proposals/{pid}/approve", json={})).status_code == 404  # already decided
    async with client(app, tokens["ti"]) as u:
        assert (await u.get("/kb/search", params={"q": "narval42"})).json()["results"]


async def test_kb_proposal_reject_and_overwrite_guard(tmp_path: Path, monkeypatch) -> None:
    from nexus_platform_worker import kb_tools

    app, master, tokens, rh, ti = await _world(tmp_path)
    await _seed(app, master, rh["id"])
    async with client(app, master) as m:
        users = {u["email"]: u["id"] for u in (await m.get("/admin/users")).json()}
    _fake_instances(app, {"tok": users["ti@corp.com"]})
    real = httpx.AsyncClient
    monkeypatch.setattr(
        kb_tools.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.ASGITransport(app=app), base_url="http://gw.test"),
    )
    propose = kb_tools.make_propose("http://gw.test", "tok")
    a = json.loads(await propose({"space": "rh", "path": "folha.md", "content": "# New payroll\n\nx\n"}))["proposal_id"]
    b = json.loads(await propose({"space": "publico", "path": "n.md", "content": "# N\n\nx\n"}))["proposal_id"]
    monkeypatch.undo()
    async with client(app, master) as m:
        listed = {p["id"]: p for p in (await m.get("/kb/proposals")).json()["proposals"]}
        assert listed[a]["exists"] is True
        # does not overwrite without explicit confirmation; the proposal stays pending
        assert (await m.post(f"/kb/proposals/{a}/approve", json={})).status_code == 409
        assert (await m.get("/kb/proposals/count")).json()["pending"] == 2
        assert (await m.post(f"/kb/proposals/{a}/approve", json={"overwrite": True})).status_code == 200
        # nonexistent destination: fails and the proposal goes back to pending
        assert (await m.post(f"/kb/proposals/{b}/approve", json={"space": "doesnotexist"})).status_code == 404
        assert (await m.get("/kb/proposals/count")).json()["pending"] == 1
        assert (await m.post(f"/kb/proposals/{b}/reject", json={"note": "duplicate"})).status_code == 200
        assert (await m.get("/kb/proposals", params={"status": "rejected"})).json()["proposals"][0]["id"] == b
