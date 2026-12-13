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
