# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E do fluxo agêntico completo SEM satélite (plano §14, Bloco A, item 5).

UM gateway real (subprocesso) + workers reais por usuário + LLM FAKE com
script de tool calls. Dois usuários (alice, bob) e um grupo, em fluxo contínuo:

  convite → cadastro → login → grupo → chat com skills reais do seed
  → vault/indexação/kanban/calendário → HITL → isolamento entre usuários
  → credenciais (org→skill, privada, write-only) → override de skill por
  usuário → admin (usuários/uso/roteamento/workers) → quota (gate, reset).

O script do LLM é global e sequencial (1 passo por chamada streaming), então
os turnos rodam um de cada vez e na ordem do SCRIPT.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from e2e_support import (
    SEED,
    answer_pending,
    invite_and_accept,
    master_token,
    stream_chat,
    system_prompts,
    tool_messages,
    _start_gateway,
    _stop_gateway,
)

NOTE = "relatorios/e2e-mensal.md"
SECRET_ORG = "valor-org-super-secreto"
SECRET_USER = "valor-privado-da-alice"

SCRIPT = [
    # T1 (alice): skill REAL do seed + skill que requer satélite (recusa com motivo)
    {"tool": "skill_view", "arguments": {"name": "brainstorm"}},
    {"tool": "skill_view", "arguments": {"name": "coding-agents"}},
    {"content": "t1-skills-ok"},
    # T2 (alice): vault + kanban + calendário
    {"tool": "vault_write", "arguments": {
        "path": NOTE, "content": "# Relatório mensal E2E\nIndicadores zebra-azul."}},
    {"tool": "kanban_manage", "arguments": {
        "action": "create_board", "path": "boards/e2e.md", "title": "Quadro E2E"}},
    {"tool": "calendar_manage", "arguments": {
        "action": "create_calendar", "path": "agenda/e2e.md", "title": "Agenda E2E"}},
    {"content": "t2-vault-ok"},
    # T3 (alice): HITL
    {"tool": "ask_user", "arguments": {"prompt": "Posso publicar o relatório mensal?", "kind": "confirm"}},
    {"content": "t3-hitl-continuou"},
    # T4 (bob): tenta ler/buscar o vault da alice — nada pode vazar
    {"tool": "vault_read", "arguments": {"path": NOTE}},
    {"tool": "vault_search", "arguments": {"query": "zebra-azul"}},
    {"content": "t4-isolamento-ok"},
    # resto (quota etc.): resposta simples repetida
    {"content": "resposta-simples"},
]


async def _wait_registry(gw, uid: str) -> list[str]:
    f = gw.data_dir / "ipc" / f"{uid}.registry.json"
    for _ in range(120):
        if f.exists() and json.loads(f.read_text())["tools"]:
            return json.loads(f.read_text())["tools"]
        await asyncio.sleep(0.5)
    raise AssertionError("worker não escreveu o registry")


@pytest.mark.timeout(900)
async def test_e2e_full_agentic_flow_two_users_one_group(tmp_path: Path):
    gw = await _start_gateway(tmp_path, tool_script=SCRIPT, seed_skills=SEED)
    try:
        master = await master_token(gw)

        # ---------------- grupo + convites + cadastro + login ----------------
        async with gw.client(master) as m:
            grp = await m.post("/admin/groups", json={
                "name": "equipe", "quota_monthly_usd": 50.0, "gate_weekly_pct": 100,
                "resets_per_month": 0})
            assert grp.status_code in (200, 201), grp.text
            gid = grp.json()["id"]
            tight = (await m.post("/admin/groups", json={
                "name": "apertado", "quota_monthly_usd": 6.0, "gate_weekly_pct": 25,
                "resets_per_month": 1, "reset_release_pct": 20, "reset_source": "pool"})).json()
        alice, alice_id = await invite_and_accept(gw, master, "alice@corp.com", gid)
        bob, bob_id = await invite_and_accept(gw, master, "bob@corp.com", tight["id"])
        assert alice_id != bob_id
        async with gw.client(master) as m:
            users = {u["email"]: u for u in (await m.get("/admin/users")).json()}
        assert {"alice@corp.com", "bob@corp.com"} <= set(users)
        # um usuário comum NÃO acessa o admin
        async with gw.client(alice) as a:
            assert (await a.get("/admin/users")).status_code == 403
        async with gw.client() as anon:
            assert (await anon.get("/api/sessions")).status_code == 401

        # ---------------- credenciais: org→skill e privada, write-only --------
        async with gw.client(master) as m:
            await m.post("/admin/skills/org", json={
                "name": "relatorio-mensal", "description": "Monta o relatório mensal",
                "content": "Use o modelo de relatório mensal e publique no vault."})
            assert (await m.post(f"/admin/skills/org/relatorio-mensal/grant/{alice_id}")).status_code == 200
            cred = (await m.put("/admin/credentials/service", json={
                "name": "erp-token", "value": SECRET_ORG, "kind": "token"})).json()
            g = await m.put(f"/admin/credentials/service/{cred['id']}/grants", json={"grants": [
                {"subject_type": "skill", "subject_id": "relatorio-mensal"},
                {"subject_type": "user", "subject_id": alice_id}]})
            assert g.status_code == 200, g.text
            listing = (await m.get("/admin/credentials/service")).json()
            assert SECRET_ORG not in json.dumps(listing)  # nem o master lê de volta
        async with gw.client(alice) as a:
            mine = await a.post("/api/credentials", json={
                "name": "meu-token", "value": SECRET_USER, "kind": "token"})
            assert mine.status_code == 201, mine.text
            assert SECRET_USER not in mine.text
            creds = (await a.get("/api/credentials")).json()
            origins = {c["name"]: c["origin"] for c in creds}
            assert origins == {"erp-token": "org", "meu-token": "user"}
            assert SECRET_ORG not in json.dumps(creds) and SECRET_USER not in json.dumps(creds)
            # editar substitui; a resposta continua sem o valor
            upd = await a.patch(f"/api/credentials/{mine.json()['id']}", json={
                "name": "meu-token", "value": SECRET_USER + "-v2", "kind": "token"})
            assert upd.status_code == 200 and "-v2" not in upd.text
        async with gw.client(bob) as b:  # bob não vê nem a org (sem grant) nem a privada da alice
            assert (await b.get("/api/credentials")).json() == []
            other = await b.patch(f"/api/credentials/{mine.json()['id']}", json={
                "name": "meu-token", "value": "roubado", "kind": "token"})
            assert other.status_code == 404

        # ---------------- T1: chat com skills reais do seed -------------------
        mark = len(gw.fake_calls)
        async with gw.client(alice) as a:
            frames, _ = await stream_chat(a, "que skills você tem?", model="platform-test")
            assert "t1-skills-ok" in json.dumps(frames, ensure_ascii=False), json.dumps(frames)[:600]
        tools = tool_messages(gw, mark)
        assert any("brainstorm" in t.lower() and "unavailable" not in t.lower()[:80] for t in tools), tools[:2]
        # coding-agents (requires: satellite) entra no catálogo mas NÃO executa
        prompts = "\n".join(system_prompts(gw, mark))
        assert "coding-agents" in prompts and "unavailable" in prompts.lower()
        assert any("coding-agents" in t and "satellite" in t.lower() for t in tools), tools[-1][:400]
        registry = await _wait_registry(gw, alice_id)
        from nexus_platform_worker.local_tools import LOCAL_TOOLS
        assert not (LOCAL_TOOLS & set(registry))  # sem satélite: tools locais nem existem

        # ---------------- T2: vault + indexação + kanban + calendário --------
        async with gw.client(alice) as a:
            frames, _ = await stream_chat(a, "registre o relatório", model="platform-test")
            assert "t2-vault-ok" in json.dumps(frames, ensure_ascii=False)
            root = gw.data_dir / "users" / alice_id / ".nexus-platform" / "vault"
            assert list(root.rglob("e2e-mensal.md"))
            hit = (await a.get("/api/vault/search", params={"q": "zebra-azul"})).json()
            paths = [str(x.get("path")) for x in hit["results"] if "e2e-mensal.md" in str(x.get("path"))]
            assert paths
            note_path = paths[0]  # o agente grava no escopo da sessão (sessions/<sid>/...)
            board = (await a.get("/api/vault/kanban", params={"path": "boards/e2e.md"})).json()
            assert board["title"] == "Quadro E2E"
            card = await a.post("/api/vault/kanban/cards", params={"path": "boards/e2e.md"},
                                json={"lane": board["lanes"][0]["id"] if board.get("lanes") else "todo",
                                      "title": "Fechar o mês"})
            assert card.status_code == 201, card.text
            ev = await a.post("/api/vault/calendar/events", params={"path": "agenda/e2e.md"},
                              json={"title": "Reunião mensal", "start": "2027-01-05T10:00:00Z"})
            assert ev.status_code == 201, ev.text
            evs = (await a.get("/api/vault/calendar/events", params={"path": "agenda/e2e.md"})).json()
            assert evs["count"] == 1
            assert "Fechar o mês" in (root / "boards" / "e2e.md").read_text(encoding="utf-8")

        # ---------------- T3: HITL (ask_user pendente → resposta → continua) --
        sid = "e2e-hitl-session"
        async with gw.client(alice) as a:
            mark = len(gw.fake_calls)
            turn = asyncio.create_task(stream_chat(a, "publique", session_id=sid, model="platform-test"))
            pending = await answer_pending(gw, alice, sid, turn, "publicar o relatório")
            assert pending["kind"] == "confirm"
            frames, _ = await asyncio.wait_for(turn, timeout=240)
            assert "t3-hitl-continuou" in json.dumps(frames, ensure_ascii=False)
            last = tool_messages(gw, mark)[-1]
            assert "yes" in last.lower() and "__timeout__" not in last
            assert (await a.get(f"/api/chat/{sid}/pending")).json().get("pending") is None

        # ---------------- T4: bob NÃO enxerga o vault da alice ----------------
        mark = len(gw.fake_calls)
        async with gw.client(bob) as b:
            frames, _ = await stream_chat(b, "leia o relatório da alice", model="platform-test")
            assert "t4-isolamento-ok" in json.dumps(frames, ensure_ascii=False)
            assert "zebra-azul" not in json.dumps(tool_messages(gw, mark))
            assert (await b.get("/api/vault/search", params={"q": "zebra-azul"})).json()["results"] == []
            assert (await b.get("/api/vault/file", params={"path": note_path})).status_code == 404
            assert (await b.get("/api/vault/file", params={"path": NOTE})).status_code == 404
            assert (await b.get("/api/vault/kanban", params={"path": "boards/e2e.md"})).status_code == 404
            tree = (await b.get("/api/vault/tree")).json()
            assert "e2e-mensal" not in json.dumps(tree)
            # o bob escreve o dele (mesmo caminho) sem tocar o da alice
            put = await b.put("/api/vault/file", json={"path": NOTE, "content": "# do bob\nbob-only"})
            assert put.status_code == 204
        async with gw.client(alice) as a:
            mine = (await a.get("/api/vault/file", params={"path": note_path})).json()
            assert "zebra-azul" in json.dumps(mine) and "bob-only" not in json.dumps(mine)
            assert (await a.get("/api/vault/search", params={"q": "bob-only"})).json()["results"] == []
        assert (gw.data_dir / "users" / bob_id / ".nexus-platform" / "vault" / NOTE).exists()
        # sessões isoladas
        async with gw.client(bob) as b:
            assert sid not in json.dumps((await b.get("/api/sessions", params={"limit": 50})).json())
            assert (await b.get(f"/api/sessions/{sid}")).status_code in (400, 404)

        # segredos nunca chegaram ao LLM
        calls = json.dumps(gw.fake_calls)
        assert SECRET_ORG not in calls and SECRET_USER not in calls

        # ---------------- override de skill por usuário -----------------------
        async with gw.client(alice) as a:
            off = await a.put("/api/skills/deep-research/enabled", json={"enabled": False})
            assert off.status_code == 200 and off.json()["enabled"] is False
        async with gw.client(bob) as b:  # o override é POR usuário
            listing = (await b.get("/api/skills")).json()
            assert any(s["name"] == "deep-research" and s["enabled"] for s in listing["skills"])
        mark = len(gw.fake_calls)
        async with gw.client(alice) as a:
            await stream_chat(a, "oi", model="platform-test")
        pa = "\n".join(system_prompts(gw, mark))
        assert "- **deep-research**" not in pa and "- **brainstorm**" in pa
        mark = len(gw.fake_calls)
        async with gw.client(bob) as b:
            await stream_chat(b, "oi", model="platform-test")
        assert "- **deep-research**" in "\n".join(system_prompts(gw, mark))
        # master liga de volta pela rota admin
        async with gw.client(master) as m:
            on = await m.put(f"/admin/users/{alice_id}/skills/deep-research", json={"enabled": True})
            assert on.status_code == 200, on.text

        # ---------------- admin: uso, workers, roteamento ----------------------
        async with gw.client(master) as m:
            usage = (await m.get("/admin/usage")).json()
            rows = {r["user_id"]: r for r in usage["rows"]}
            assert rows[alice_id]["cost_usd"] > 0 and rows[bob_id]["cost_usd"] > 0
            workers = (await m.get("/admin/workers")).json()
            assert {w["user_id"] for w in workers} >= {alice_id, bob_id}
            for path in ("/admin/routing/status", "/admin/routing/decisions", "/admin/routing/summary"):
                r = await m.get(path)
                assert r.status_code == 200, (path, r.text)
            ovw = (await m.get("/admin/sessions", params={"user_id": alice_id})).json()
            assert ovw  # sessões de login da alice (revogáveis em 1 clique)
            groups = {g["id"]: g for g in (await m.get("/admin/groups")).json()}
            assert {gid, tight["id"]} <= set(groups)

        # ---------------- quota: gate semanal → reset → esgota ------------------
        async with gw.client(master) as m:
            snap = (await m.get(f"/admin/users/{bob_id}/quota")).json()
            assert snap["unlimited"] is False and snap["allowance_usd"] == pytest.approx(6.0)
            assert snap["week_gate_usd"] == pytest.approx(1.5)  # 25% de $6
        async with gw.client(bob) as b:
            blocked = None
            for i in range(14):
                frames, _ = await stream_chat(b, f"msg {i}", model="platform-test")
                txt = json.dumps(frames, ensure_ascii=False)
                if "quota_exceeded" in txt:
                    blocked = txt
                    break
            assert blocked, "bob deveria bater o gate"
            assert "weekly" in blocked, blocked[:400]
            q = (await b.get("/quota")).json()
            assert q["resets_left"] == 1
            rs = await b.post("/quota/reset")
            assert rs.status_code == 200, rs.text
            assert rs.json()["released_usd"] > 0
            frames, _ = await stream_chat(b, "depois do reset", model="platform-test")
            assert "quota_exceeded" not in json.dumps(frames), json.dumps(frames)[:300]
            # esgota de novo → sem resets sobrando → 409
            for i in range(14):
                frames, _ = await stream_chat(b, f"de novo {i}", model="platform-test")
                if "quota_exceeded" in json.dumps(frames):
                    break
            denied = await b.post("/quota/reset")
            assert denied.status_code == 409
            assert denied.json()["code"] == "quota_reset_resets_exhausted"
        # a alice (outro grupo/teto) não foi afetada pelo gate do bob
        async with gw.client(alice) as a:
            frames, _ = await stream_chat(a, "ainda funciona?", model="platform-test")
            assert "quota_exceeded" not in json.dumps(frames)
        # master reseta por admin (cota do bob já sem resets próprios)
        async with gw.client(master) as m:
            adm = await m.post(f"/admin/users/{bob_id}/quota-reset")
            assert adm.status_code in (200, 409), adm.text
            # associação usuário↔grupo: mover o bob para a equipe (200) e voltar
            mv = await m.put(f"/admin/users/{bob_id}", json={"group_id": gid})
            assert mv.status_code == 200, mv.text
            users = {u["email"]: u for u in (await m.get("/admin/users")).json()}
            assert users["bob@corp.com"].get("plan_id", users["bob@corp.com"].get("group_id")) == gid
    finally:
        await _stop_gateway(gw)
