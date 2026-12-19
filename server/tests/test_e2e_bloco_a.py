# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E do bloco A — fluxo agêntico completo SEM satélite (§14).

Gateway real + upstream LLM fake com SCRIPT AGÊNTICO (tool_call → execução
server-side pela tool do core → content final) + worker nexus real:
  1. turno agêntico: o agente escreve no vault via tool e responde
  2. o arquivo existe no home do usuário (.nexus-platform/vault)
  3. FTS do vault encontra a nota via API
  4. degradação sem satélite: pedido de terminal responde com graça
  5. entitlement: dispatch sem instance token ⇒ 401 (o 403 can_satellite é
     coberto nos testes do relay)

E skills org (§7): promote → grant → materializa no spawn do worker.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import stream_chat
from test_smoke_two_users import (
    _start_gateway,
    _stop_gateway,
)


async def _master_token(gw) -> str:
    async with gw.client() as anon:
        boot = await anon.post(
            "/auth/bootstrap", json={"email": "m@corp.com", "password": "pw123456"}
        )
        if boot.status_code == 200:
            return str(boot.json()["token"])
        login = await anon.post(
            "/auth/login", json={"email": "m@corp.com", "password": "pw123456"}
        )
        return str(login.json()["token"])


async def _uid_of(gw, master: str, email: str) -> str:
    async with gw.client(master) as m:
        users = (await m.get("/admin/users")).json()
    for u in users:
        if u.get("email") == email:
            return str(u["id"])
    return ""


async def _ensure_sid(client: httpx.AsyncClient, sid: str) -> str:
    if sid:
        return sid
    listing = (await client.get("/api/sessions", params={"limit": 5})).json()
    if isinstance(listing, list) and listing:
        first = listing[0]
        if isinstance(first, dict) and first.get("id"):
            return str(first["id"])
    return ""


@pytest.mark.timeout(600)
async def test_e2e_agentic_flow_without_satellite(tmp_path: Path):
    gw = await _start_gateway(
        tmp_path,
        tool_script=[
            {
                "tool": "vault_write",
                "arguments": {
                    "path": "agente/teste-e2e.md",
                    "content": "# Teste E2E\nCriado pelo agente.",
                },
            },
            {"content": "Nota criada com sucesso no seu vault."},
        ],
    )
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans",
                    json={"name": "std", "quota_monthly_usd": 50.0, "gate_weekly_pct": 50},
                )
            ).json()
            inv = (
                await m.post(
                    "/admin/invites",
                    json={"email": "ana@corp.com", "plan_id": plan["id"], "ttl_hours": 24},
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw-ana"}
            )
        user_token = acc.json()["token"]
        uid = await _uid_of(gw, master, "ana@corp.com")
        assert uid

        # --- 1. turno AGÊNTICO: tool_call de vault_write executado ----------
        async with gw.client(user_token) as user:
            frames, sid = await stream_chat(
                user, "crie uma nota de teste no vault", model="platform-test"
            )
            sid = await _ensure_sid(user, sid)
            reply = json.dumps(frames, ensure_ascii=False)
            for ci, fc in enumerate(gw.fake_calls):
                msgs = fc.get("messages") or []
                roles = [m.get("role") for m in msgs]
                last_user = next(
                    (str(m.get("content"))[:60] for m in reversed(msgs) if m.get("role") == "user"),
                    "",
                )
                print(
                    f"DEBUG arrival {ci}: roles={roles} "
                    f"stream={fc.get('stream')} last_user={last_user!r}"
                )
            assert "Nota criada com sucesso" in reply, reply[:600]

            # --- 2. o arquivo existe no home do usuário ------------------------
            # o vault escopo-a escritas por sessão: vault/sessions/<sid>/...
            vault_root_dir = gw.data_dir / "users" / uid / ".nexus-platform" / "vault"
            vault_files = list(vault_root_dir.rglob("teste-e2e.md"))
            print("DEBUG vault:", uid, "→", [str(v) for v in vault_files])
            for fc in gw.fake_calls:
                for m in fc.get("messages") or []:
                    if m.get("role") == "tool":
                        print("DEBUG tool_result:", str(m.get("content"))[:400])
            assert vault_files, "o agente não escreveu no vault"
            assert "Teste E2E" in vault_files[0].read_text(encoding="utf-8")

            # --- 3. FTS encontra a nota criada pelo agente ---------------------
            search = await user.get("/api/vault/search", params={"q": "Teste E2E"})
            assert search.status_code == 200
            results = search.json().get("results", [])
            assert any(
                "agente/teste-e2e.md" in str(r.get("path", "")) for r in results
            ), results[:3]

            # --- 4. degradação sem satélite: terminal não existe, com graça ----
            frames, _ = await stream_chat(
                user, "rode ls -la no terminal", model="platform-test"
            )
            reply2 = json.dumps(frames, ensure_ascii=False)
            assert "fake-reply" in reply2 or len(reply2) > 20
            assert not any(
                f.get("status") in (500, 503) for f in frames if isinstance(f, dict)
            )

        # --- 5. instance token obrigatório -----------------------------------
        async with gw.client() as anon:
            r = await anon.post(
                "/internal/bridge/dispatch",
                json={"tool": "terminal", "args": {}},
                headers={"X-User-Id": uid},
            )
            assert r.status_code == 401
    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(300)
async def test_org_skills_promote_grant_materialize(tmp_path: Path):
    """§7: promote org → grant → sync materializa no spawn do worker."""
    gw = await _start_gateway(tmp_path)
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            r = await m.post(
                "/admin/skills/org",
                json={
                    "name": "politica-interna",
                    "description": "Política interna da empresa",
                    "content": "Siga a política de segurança da empresa em toda resposta.",
                },
            )
            assert r.status_code == 200
            listing = (await m.get("/admin/skills/org")).json()
            assert any(s["name"] == "politica-interna" for s in listing)

            plan = (
                await m.post("/admin/plans", json={"name": "fam", "quota_monthly_usd": 10.0})
            ).json()
            inv = (
                await m.post(
                    "/admin/invites", json={"email": "f@corp.com", "plan_id": plan["id"]}
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw"}
            )
        user_token = acc.json()["token"]
        uid = await _uid_of(gw, master, "f@corp.com")

        # grant ANTES do primeiro spawn do usuário ⇒ materializa no boot
        async with gw.client(master) as m:
            g = await m.post(f"/admin/skills/org/politica-interna/grant/{uid}")
            assert g.status_code == 200

        async with gw.client(user_token) as user:
            frames, sid = await stream_chat(user, "oi", model="platform-test")
            sid = await _ensure_sid(user, sid)
            assert sid

            skill_md = (
                gw.data_dir
                / "users"
                / uid
                / ".nexus-platform"
                / "skills"
                / "politica-interna"
                / "SKILL.md"
            )
            assert skill_md.exists(), f"org skill não materializada: {skill_md}"
            assert "política de segurança" in skill_md.read_text(encoding="utf-8")
    finally:
        await _stop_gateway(gw)


# =============================================================================
# Fluxo agêntico COMPLETO (critério de saída do bloco A, plano mestre §14).
# Gateway real + worker real + LLM fake com script; satélite fake em processo.
# =============================================================================
import asyncio  # noqa: E402

from conftest import FAKE_KEY_ENV, FAKE_UPSTREAM_KEY, make_config, serve_fake_llm  # noqa: E402
from nexus_platform_server.app import create_app  # noqa: E402
from test_terminal_sandbox import _dispatch, _serve, _user  # noqa: E402

ORG_SKILL = "relatorio-mensal"


async def _accept(gw, master: str, email: str, plan_id: str, password: str = "pw-e2e-123") -> str:
    async with gw.client(master) as m:
        inv = (
            await m.post(
                "/admin/invites", json={"email": email, "plan_id": plan_id, "ttl_hours": 24}
            )
        ).json()
    async with gw.client() as anon:
        acc = await anon.post("/auth/accept", json={"token": inv["token"], "password": password})
    assert acc.status_code == 200, acc.text
    return str(acc.json()["token"])


@pytest.mark.timeout(900)
async def test_e2e_fluxo_agentico_completo(tmp_path: Path):
    """login → chat com skill → vault/indexação → kanban/calendário → HITL
    (ask_user respondido pelo usuário) → credenciais (grant org→skill,
    write-only) → admin/convites. Quota e satélite têm testes próprios abaixo."""
    gw = await _start_gateway(
        tmp_path,
        tool_script=[
            {"tool": "skill_view", "arguments": {"name": ORG_SKILL}},
            {"tool": "vault_write", "arguments": {
                "path": "relatorios/e2e-mensal.md",
                "content": "# Relatório mensal E2E\nIndicadores zebra-azul.",
            }},
            {"tool": "kanban_manage", "arguments": {
                "action": "create_board", "path": "boards/e2e.md", "title": "Quadro E2E"}},
            {"tool": "calendar_manage", "arguments": {
                "action": "create_calendar", "path": "agenda/e2e.md", "title": "Agenda E2E"}},
            {"tool": "ask_user", "arguments": {
                "prompt": "Posso publicar o relatório mensal?", "kind": "confirm"}},
            {"content": "Fluxo concluído com a confirmação do usuário."},
        ],
    )
    try:
        # --- login: bootstrap do master, depois login por e-mail/senha --------
        master = await _master_token(gw)
        async with gw.client() as anon:
            bad = await anon.post("/auth/login", json={"email": "m@corp.com", "password": "errada"})
            assert bad.status_code == 401

        # --- admin: skill org, plano, convite, credencial org com grant ------
        async with gw.client(master) as m:
            r = await m.post("/admin/skills/org", json={
                "name": ORG_SKILL,
                "description": "Monta o relatório mensal da empresa",
                "content": "Use o modelo de relatório mensal e publique no vault.",
            })
            assert r.status_code == 200, r.text
            plan = (await m.post("/admin/plans", json={"name": "e2e", "quota_monthly_usd": 50.0})).json()
        user_token = await _accept(gw, master, "bia@corp.com", plan["id"])
        uid = await _uid_of(gw, master, "bia@corp.com")
        assert uid
        async with gw.client() as anon:  # convite é uso único; o login prova a senha
            ok = await anon.post("/auth/login", json={"email": "bia@corp.com", "password": "pw-e2e-123"})
            assert ok.status_code == 200 and ok.json()["token"]

        async with gw.client(master) as m:
            assert (await m.post(f"/admin/skills/org/{ORG_SKILL}/grant/{uid}")).status_code == 200
            cred = await m.put("/admin/credentials/service", json={
                "name": "erp-token", "value": "valor-super-secreto-e2e", "kind": "token"})
            assert cred.status_code == 200
            g = await m.put(f"/admin/credentials/service/{cred.json()['id']}/grants", json={"grants": [
                {"subject_type": "skill", "subject_id": ORG_SKILL},
                {"subject_type": "user", "subject_id": uid},
            ]})
            assert g.status_code == 200, g.text
            # master também NÃO lê o valor de volta (write-only)
            listing = (await m.get("/admin/credentials/service")).json()
            assert "valor-super-secreto-e2e" not in json.dumps(listing)
            subjects = {(x["subject_type"], x["subject_id"])
                        for c in listing if c["name"] == "erp-token" for x in c["grants"]}
            assert ("skill", ORG_SKILL) in subjects

        # --- chat: skill + vault + kanban + calendário + HITL ------------------
        sid = "e2e-hitl-session"
        async with gw.client(user_token) as user:
            turn = asyncio.create_task(
                stream_chat(user, "gere o relatório mensal", session_id=sid, model="platform-test")
            )
            answered = False
            async with gw.client(user_token) as poller:
                for _ in range(600):  # até ~5 min (spawn do worker incluso)
                    if turn.done():
                        break
                    r = await poller.get(f"/api/chat/{sid}/pending")
                    pending = r.json().get("pending") if r.status_code == 200 else None
                    if pending and "publicar o relatório" in pending["prompt"]:
                        assert pending["kind"] == "confirm"
                        ans = await poller.post(
                            f"/api/chat/{sid}/respond",
                            json={"request_id": pending["request_id"], "answer": "yes"},
                        )
                        assert ans.status_code == 204, ans.text
                        answered = True
                        break
                    await asyncio.sleep(0.5)
            assert answered, "o ask_user nunca apareceu como pendente"
            frames, _ = await asyncio.wait_for(turn, timeout=240)
            reply = json.dumps(frames, ensure_ascii=False)
            assert "Fluxo concluído" in reply, reply[:800]

            # skill: o corpo da skill org chegou ao modelo como tool result
            tool_msgs = [
                str(m.get("content")) for fc in gw.fake_calls
                for m in (fc.get("messages") or []) if m.get("role") == "tool"
            ]
            assert any("modelo de relatório mensal" in t for t in tool_msgs), tool_msgs[:3]
            # HITL: a resposta do usuário voltou ao modelo (não "__timeout__")
            assert any("yes" in t.lower() and "__timeout__" not in t for t in tool_msgs[-2:]), tool_msgs[-2:]

            # vault + indexação (FTS) do que o agente escreveu
            root = gw.data_dir / "users" / uid / ".nexus-platform" / "vault"
            assert list(root.rglob("e2e-mensal.md")), "vault_write não gravou"
            search = await user.get("/api/vault/search", params={"q": "zebra-azul"})
            assert search.status_code == 200
            assert any("e2e-mensal.md" in str(x.get("path", "")) for x in search.json().get("results", []))

            # kanban e calendário são arquivos do vault do usuário
            board = list(root.rglob("boards/e2e.md"))
            cal = list(root.rglob("agenda/e2e.md"))
            assert board and "kanban-plugin" in board[0].read_text(encoding="utf-8")
            assert cal and "calendar-plugin" in cal[0].read_text(encoding="utf-8")

            # credenciais: o usuário vê a org (metadados), NUNCA o valor
            creds = (await user.get("/api/credentials")).json()
            erp = next(c for c in creds if c["name"] == "erp-token")
            assert erp["origin"] == "org" and "valor-super-secreto-e2e" not in json.dumps(creds)
            # ...e o valor também não vazou para nenhuma chamada ao modelo
            assert "valor-super-secreto-e2e" not in json.dumps(gw.fake_calls)

        # --- admin: convite revogado/uso único e isolamento entre usuários ------
        async with gw.client(master) as m:
            users = (await m.get("/admin/users")).json()
            assert {u["email"] for u in users} >= {"m@corp.com", "bia@corp.com"}
        other = await _accept(gw, master, "caio@corp.com", plan["id"])
        async with gw.client(other) as c2:
            assert "erp-token" not in {x["name"] for x in (await c2.get("/api/credentials")).json()}
            sess = (await c2.get("/api/sessions", params={"limit": 20})).json()
            assert sid not in json.dumps(sess)  # sessão da Bia invisível ao Caio
    finally:
        await _stop_gateway(gw)


async def test_e2e_quota_exceeded_is_402_never_429(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(FAKE_KEY_ENV, FAKE_UPSTREAM_KEY)
    calls: list = []
    fake, fake_port = await serve_fake_llm(calls, upstream_key=FAKE_UPSTREAM_KEY)
    cfg = make_config(
        tmp_path / "platform",
        models=[{"name": "platform-test", "base_url": f"http://127.0.0.1:{fake_port}/v1", "default": True}],
        sweep_secs=9999,
    )
    app = create_app(cfg)
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    port = int(server.servers[0].sockets[0].getsockname()[1])
    try:
        store = app.state.platform.store
        store.create_plan("p-q", "tiny", 0.25, 100, 0, 0, "pool", flags_json="{}")
        u = app.state.platform.auth.create_user("q@x.com", "pw123456", role="user", plan_id="p-q")
        from types import SimpleNamespace

        app.state.platform.supervisor._workers[str(u["id"])] = SimpleNamespace(
            token="inst-q", user_id=str(u["id"]), proc=SimpleNamespace(poll=lambda: None)
        )
        statuses: list[int] = []
        body = {"model": "platform-test", "messages": [{"role": "user", "content": "oi"}]}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
            for _ in range(8):
                r = await c.post("/internal/llm/v1/chat/completions", json=body,
                                 headers={"Authorization": "Bearer inst-q"})
                statuses.append(r.status_code)
                if r.status_code != 200:
                    assert r.status_code == 402, (r.status_code, r.text)
                    assert r.json()["error"]["code"] == "quota_exceeded", r.text
                    break
        assert 200 in statuses and statuses[-1] == 402, statuses
        assert 429 not in statuses
    finally:
        server.should_exit = True
        fake.should_exit = True
        await asyncio.sleep(0.1)


async def test_e2e_tres_caminhos_de_degradacao_do_satelite(tmp_path: Path):
    """§14.1 com satélite fake em processo: (1) plano sem a capability → 403;
    (2) habilitado mas sem satélite → device_offline + op parkada (24 h);
    (3) satélite conectado → resultado chega; recusa dele volta como está.
    A versão com worker real e WebSocket está em test_degradation.py."""
    from types import SimpleNamespace

    app, server, port = await _serve(tmp_path)
    try:
        # ---- 1. NÃO habilitado ------------------------------------------------
        _user(app, {"can_satellite": False})
        r = await _dispatch(port, {"tool": "filesystem", "args": {"op": "list"}})
        assert r.status_code == 403 and r.json()["error"]["code"] == "satellite_not_enabled"
        assert app.state.platform.store.queued_pending_ops_for_user(
            next(iter(app.state.platform.supervisor._workers))
        ) == []
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)

    app, server, port = await _serve(tmp_path / "b")
    try:
        uid = _user(app, {})  # sem flag ⇒ permitido por padrão
        # ---- 2. habilitado, sem satélite ⇒ device_offline + park ----------------
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "make deploy"}})
        assert r.status_code == 409 and r.json()["error"]["code"] == "device_offline"
        queued = app.state.platform.store.queued_pending_ops_for_user(uid)
        assert len(queued) == 1 and queued[0]["tool"] == "terminal"  # confirmação local fica p/ o satélite

        # ---- 3. satélite conecta ⇒ execução; recusa dele NÃO é contornada --------
        hub = app.state.platform.relay_hub
        hub._user_of["dev-1"] = uid
        hub._conns["dev-1"] = SimpleNamespace()
        verdict = {"ok": True}

        async def _send(ws, frame):
            call_id = json.loads(frame)["call_id"]
            res = ({"ok": True, "call_id": call_id, "result": {"exit_code": 0, "stdout": "ok"}}
                   if verdict["ok"] else
                   {"ok": False, "call_id": call_id, "error": {"code": "rejected", "message": "no"}})
            hub._pending[call_id].set_result(res)

        hub._send = _send  # type: ignore[method-assign]
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"}})
        assert r.status_code == 200 and r.json()["ok"] is True
        verdict["ok"] = False
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "rm -rf x"}})
        assert r.json()["ok"] is False and r.json()["error"]["code"] == "rejected"
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)
