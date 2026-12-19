# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E of the full agentic flow WITHOUT a satellite (plan §14, Block A, item 5).

ONE real gateway (subprocess) + real per-user workers + FAKE LLM with a
tool-call script. Two users (alice, bob) and a group, in a continuous flow:

  invite → signup → login → group → chat with real seed skills
  → vault/indexing/kanban/calendar → HITL → isolation between users
  → credentials (org→skill, private, write-only) → per-user skill
  override → admin (users/usage/routing/workers) → quota (gate, reset).

The LLM script is global and sequential (1 step per streaming call), so
the turns run one at a time and in SCRIPT order.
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

NOTE = "reports/e2e-monthly.md"
SECRET_ORG = "valor-org-super-secreto"
SECRET_USER = "alice-private-value"

SCRIPT = [
    # T1 (alice): REAL seed skill + a skill that requires the satellite (refused with a reason)
    {"tool": "skill_view", "arguments": {"name": "brainstorm"}},
    {"tool": "skill_view", "arguments": {"name": "coding-agents"}},
    {"content": "t1-skills-ok"},
    # T2 (alice): vault + kanban + calendar
    {"tool": "vault_write", "arguments": {
        "path": NOTE, "content": "# Monthly report E2E\nIndicadores zebra-blue."}},
    {"tool": "kanban_manage", "arguments": {
        "action": "create_board", "path": "boards/e2e.md", "title": "Quadro E2E"}},
    {"tool": "calendar_manage", "arguments": {
        "action": "create_calendar", "path": "agenda/e2e.md", "title": "Agenda E2E"}},
    {"content": "t2-vault-ok"},
    # T3 (alice): HITL
    {"tool": "ask_user", "arguments": {"prompt": "May I publish the monthly report?", "kind": "confirm"}},
    {"content": "t3-hitl-continued"},
    # T4 (bob): tries to read/search alice's vault — nothing may leak
    {"tool": "vault_read", "arguments": {"path": NOTE}},
    {"tool": "vault_search", "arguments": {"query": "zebra-blue"}},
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
    raise AssertionError("worker did not write the registry")


@pytest.mark.timeout(900)
async def test_e2e_full_agentic_flow_two_users_one_group(tmp_path: Path):
    gw = await _start_gateway(tmp_path, tool_script=SCRIPT, seed_skills=SEED)
    try:
        master = await master_token(gw)

        # ---------------- grupo + convites + cadastro + login ----------------
        async with gw.client(master) as m:
            grp = await m.post("/admin/groups", json={
                "name": "team", "quota_monthly_usd": 50.0, "gate_weekly_pct": 100,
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
        # an ordinary user does NOT access the admin
        async with gw.client(alice) as a:
            assert (await a.get("/admin/users")).status_code == 403
        async with gw.client() as anon:
            assert (await anon.get("/api/sessions")).status_code == 401

        # ---------------- credentials: org→skill and private, write-only --------
        async with gw.client(master) as m:
            await m.post("/admin/skills/org", json={
                "name": "monthly-report", "description": "Builds the monthly report",
                "content": "Use the monthly report template and publish it to the vault."})
            assert (await m.post(f"/admin/skills/org/monthly-report/grant/{alice_id}")).status_code == 200
            cred = (await m.put("/admin/credentials/service", json={
                "name": "erp-token", "value": SECRET_ORG, "kind": "token"})).json()
            g = await m.put(f"/admin/credentials/service/{cred['id']}/grants", json={"grants": [
                {"subject_type": "skill", "subject_id": "monthly-report"},
                {"subject_type": "user", "subject_id": alice_id}]})
            assert g.status_code == 200, g.text
            listing = (await m.get("/admin/credentials/service")).json()
            assert SECRET_ORG not in json.dumps(listing)  # not even the master reads it back
        async with gw.client(alice) as a:
            mine = await a.post("/api/credentials", json={
                "name": "my-token", "value": SECRET_USER, "kind": "token"})
            assert mine.status_code == 201, mine.text
            assert SECRET_USER not in mine.text
            creds = (await a.get("/api/credentials")).json()
            origins = {c["name"]: c["origin"] for c in creds}
            assert origins == {"erp-token": "org", "my-token": "user"}
            assert SECRET_ORG not in json.dumps(creds) and SECRET_USER not in json.dumps(creds)
            # editing replaces; the response still omits the value
            upd = await a.patch(f"/api/credentials/{mine.json()['id']}", json={
                "name": "my-token", "value": SECRET_USER + "-v2", "kind": "token"})
            assert upd.status_code == 200 and "-v2" not in upd.text
        async with gw.client(bob) as b:  # bob sees neither the org (no grant) nor alice's private one
            assert (await b.get("/api/credentials")).json() == []
            other = await b.patch(f"/api/credentials/{mine.json()['id']}", json={
                "name": "my-token", "value": "stolen", "kind": "token"})
            assert other.status_code == 404

        # ---------------- T1: chat with real seed skills -------------------
        mark = len(gw.fake_calls)
        async with gw.client(alice) as a:
            frames, _ = await stream_chat(a, "what skills do you have?", model="platform-test")
            assert "t1-skills-ok" in json.dumps(frames, ensure_ascii=False), json.dumps(frames)[:600]
        tools = tool_messages(gw, mark)
        assert any("brainstorm" in t.lower() and "unavailable" not in t.lower()[:80] for t in tools), tools[:2]
        # coding-agents (requires: satellite) enters the catalog but does NOT execute
        prompts = "\n".join(system_prompts(gw, mark))
        assert "coding-agents" in prompts and "unavailable" in prompts.lower()
        assert any("coding-agents" in t and "satellite" in t.lower() for t in tools), tools[-1][:400]
        registry = await _wait_registry(gw, alice_id)
        from nexus_platform_worker.local_tools import LOCAL_TOOLS
        assert not (LOCAL_TOOLS & set(registry))  # no satellite: local tools do not even exist

        # ---------------- T2: vault + indexing + kanban + calendar --------
        async with gw.client(alice) as a:
            frames, _ = await stream_chat(a, "record the report", model="platform-test")
            assert "t2-vault-ok" in json.dumps(frames, ensure_ascii=False)
            root = gw.data_dir / "users" / alice_id / ".nexus-platform" / "vault"
            assert list(root.rglob("e2e-monthly.md"))
            hit = (await a.get("/api/vault/search", params={"q": "zebra-blue"})).json()
            paths = [str(x.get("path")) for x in hit["results"] if "e2e-monthly.md" in str(x.get("path"))]
            assert paths
            note_path = paths[0]  # the agent writes in the session scope (sessions/<sid>/...)
            board = (await a.get("/api/vault/kanban", params={"path": "boards/e2e.md"})).json()
            assert board["title"] == "Quadro E2E"
            card = await a.post("/api/vault/kanban/cards", params={"path": "boards/e2e.md"},
                                json={"lane": board["lanes"][0]["id"] if board.get("lanes") else "todo",
                                      "title": "Close the month"})
            assert card.status_code == 201, card.text
            ev = await a.post("/api/vault/calendar/events", params={"path": "agenda/e2e.md"},
                              json={"title": "Monthly meeting", "start": "2027-01-05T10:00:00Z"})
            assert ev.status_code == 201, ev.text
            evs = (await a.get("/api/vault/calendar/events", params={"path": "agenda/e2e.md"})).json()
            assert evs["count"] == 1
            assert "Close the month" in (root / "boards" / "e2e.md").read_text(encoding="utf-8")

        # ---------------- T3: HITL (ask_user pendente → resposta → continua) --
        sid = "e2e-hitl-session"
        async with gw.client(alice) as a:
            mark = len(gw.fake_calls)
            turn = asyncio.create_task(stream_chat(a, "publique", session_id=sid, model="platform-test"))
            pending = await answer_pending(gw, alice, sid, turn, "publish the monthly report")
            assert pending["kind"] == "confirm"
            frames, _ = await asyncio.wait_for(turn, timeout=240)
            assert "t3-hitl-continued" in json.dumps(frames, ensure_ascii=False)
            last = tool_messages(gw, mark)[-1]
            assert "yes" in last.lower() and "__timeout__" not in last
            assert (await a.get(f"/api/chat/{sid}/pending")).json().get("pending") is None

        # ---------------- T4: bob does NOT see alice's vault ----------------
        mark = len(gw.fake_calls)
        async with gw.client(bob) as b:
            frames, _ = await stream_chat(b, "read the report from alice", model="platform-test")
            assert "t4-isolamento-ok" in json.dumps(frames, ensure_ascii=False)
            assert "zebra-blue" not in json.dumps(tool_messages(gw, mark))
            assert (await b.get("/api/vault/search", params={"q": "zebra-blue"})).json()["results"] == []
            assert (await b.get("/api/vault/file", params={"path": note_path})).status_code == 404
            assert (await b.get("/api/vault/file", params={"path": NOTE})).status_code == 404
            assert (await b.get("/api/vault/kanban", params={"path": "boards/e2e.md"})).status_code == 404
            tree = (await b.get("/api/vault/tree")).json()
            assert "e2e-monthly" not in json.dumps(tree)
            # bob writes his own (same path) without touching alice's
            put = await b.put("/api/vault/file", json={"path": NOTE, "content": "# bob's\nbob-only"})
            assert put.status_code == 204
        async with gw.client(alice) as a:
            mine = (await a.get("/api/vault/file", params={"path": note_path})).json()
            assert "zebra-blue" in json.dumps(mine) and "bob-only" not in json.dumps(mine)
            assert (await a.get("/api/vault/search", params={"q": "bob-only"})).json()["results"] == []
        assert (gw.data_dir / "users" / bob_id / ".nexus-platform" / "vault" / NOTE).exists()
        # isolated sessions
        async with gw.client(bob) as b:
            assert sid not in json.dumps((await b.get("/api/sessions", params={"limit": 50})).json())
            assert (await b.get(f"/api/sessions/{sid}")).status_code in (400, 404)

        # secrets never reached the LLM
        calls = json.dumps(gw.fake_calls)
        assert SECRET_ORG not in calls and SECRET_USER not in calls

        # ---------------- per-user skill override -----------------------
        async with gw.client(alice) as a:
            off = await a.put("/api/skills/deep-research/enabled", json={"enabled": False})
            assert off.status_code == 200 and off.json()["enabled"] is False
        async with gw.client(bob) as b:  # the override is PER user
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
        # master turns it back on via the admin route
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
            assert ovw  # alice's login sessions (revocable in 1 click)
            groups = {g["id"]: g for g in (await m.get("/admin/groups")).json()}
            assert {gid, tight["id"]} <= set(groups)

        # ---------------- quota: gate semanal → reset → esgota ------------------
        async with gw.client(master) as m:
            snap = (await m.get(f"/admin/users/{bob_id}/quota")).json()
            assert snap["unlimited"] is False and snap["allowance_usd"] == pytest.approx(6.0)
            assert snap["week_gate_usd"] == pytest.approx(1.5)  # 25% of $6
        async with gw.client(bob) as b:
            blocked = None
            for i in range(14):
                frames, _ = await stream_chat(b, f"msg {i}", model="platform-test")
                txt = json.dumps(frames, ensure_ascii=False)
                if "quota_exceeded" in txt:
                    blocked = txt
                    break
            assert blocked, "bob should hit the gate"
            assert "weekly" in blocked, blocked[:400]
            q = (await b.get("/quota")).json()
            assert q["resets_left"] == 1
            rs = await b.post("/quota/reset")
            assert rs.status_code == 200, rs.text
            assert rs.json()["released_usd"] > 0
            frames, _ = await stream_chat(b, "after the reset", model="platform-test")
            assert "quota_exceeded" not in json.dumps(frames), json.dumps(frames)[:300]
            # exhausts again → no resets left → 409
            for i in range(14):
                frames, _ = await stream_chat(b, f"again {i}", model="platform-test")
                if "quota_exceeded" in json.dumps(frames):
                    break
            denied = await b.post("/quota/reset")
            assert denied.status_code == 409
            assert denied.json()["code"] == "quota_reset_resets_exhausted"
        # alice (another group/ceiling) was not affected by bob's gate
        async with gw.client(alice) as a:
            frames, _ = await stream_chat(a, "ainda funciona?", model="platform-test")
            assert "quota_exceeded" not in json.dumps(frames)
        # master resets via admin (bob's quota already out of own resets)
        async with gw.client(master) as m:
            adm = await m.post(f"/admin/users/{bob_id}/quota-reset")
            assert adm.status_code in (200, 409), adm.text
            # user↔group association: move bob to the team (200) and back
            mv = await m.put(f"/admin/users/{bob_id}", json={"group_id": gid})
            assert mv.status_code == 200, mv.text
            users = {u["email"]: u for u in (await m.get("/admin/users")).json()}
            assert users["bob@corp.com"].get("plan_id", users["bob@corp.com"].get("group_id")) == gid
    finally:
        await _stop_gateway(gw)
