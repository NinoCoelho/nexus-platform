# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E §14.1 — per-user skill overrides, with a real worker.

Real gateway + real worker + fake LLM: the user turns a skill off via the API and
the skill disappears from the worker's CATALOG on the next turn (proved by the system prompt
recorded by the fake upstream — the same mechanism the agent sees). Master changes
on behalf of another user. The toggle applies live (capability-state.json), without respawn.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import stream_chat
from test_e2e_bloco_a import _master_token, _uid_of
from test_smoke_two_users import GatewayProcess, _start_gateway, _stop_gateway

SEED = "deep-research,coding-agents,brainstorm"


def _system_prompts(gw: GatewayProcess) -> list[str]:
    prompts = []
    for call in gw.fake_calls:
        for message in call.get("messages") or []:
            if message.get("role") == "system":
                prompts.append(str(message.get("content") or ""))
    return prompts


async def _accept_invitation(gw, email: str, password: str, plan_id: str, master: str) -> tuple[str, str]:
    async with gw.client(master) as m:
        inv = (
            await m.post(
                "/admin/invites",
                json={"email": email, "plan_id": plan_id, "ttl_hours": 24},
            )
        ).json()
    async with gw.client() as anon:
        acc = await anon.post(
            "/auth/accept", json={"token": inv["token"], "password": password}
        )
    return str(acc.json()["token"]), email


@pytest.mark.timeout(600)
async def test_disabled_skill_leaves_the_worker_catalog(tmp_path: Path):
    gw = await _start_gateway(tmp_path, seed_skills=SEED, tool_script=[{"content": "ok"}])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans",
                    json={"name": "std2", "quota_monthly_usd": 50.0, "gate_weekly_pct": 50},
                )
            ).json()
        user_token, _email = await _accept_invitation(
            gw, "skip-skill@corp.com", "pw-skip", plan["id"], master
        )
        uid = await _uid_of(gw, master, "skip-skill@corp.com")
        assert uid

        # --- turn 1: deep-research in the catalog -----------------------------
        gw.fake_calls.clear()
        async with gw.client(user_token) as user:
            await stream_chat(user, "oi", model="platform-test")
        assert gw.fake_calls, "no call to the fake LLM"
        assert any("- **deep-research**" in p for p in _system_prompts(gw)), (
            "deep-research should be in the worker's catalog"
        )

        # --- the user TURNS OFF deep-research via the API -----------------------
        async with gw.client(user_token) as user:
            listing = (await user.get("/api/skills")).json()
            assert {s["name"] for s in listing["skills"]} == set(SEED.split(","))
            off = await user.put(
                "/api/skills/deep-research/enabled", json={"enabled": False}
            )
            assert off.status_code == 200 and off.json()["enabled"] is False
            listing = (await user.get("/api/skills")).json()
            assert any(s["name"] == "deep-research" and s["enabled"] is False for s in listing["skills"])

        # The live state was already rewritten (same mechanism as the capabilities).
        state_file = (
            gw.data_dir / "users" / uid / ".nexus-platform" / "capability-state.json"
        )
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["disabled_skills"] == ["deep-research"]

        # --- turn 2 (worker ALREADY RUNNING): the skill disappears from the catalog ----------
        gw.fake_calls.clear()
        async with gw.client(user_token) as user:
            await stream_chat(user, "hi again", model="platform-test")
        prompts = _system_prompts(gw)
        assert prompts, "turn 2 did not reach the fake LLM"
        # The check is by the catalog LINE ("- name — description"), not by
        # substring: the prompt boilerplate cites hyphens as a generic example.
        assert all(
            "- **deep-research**" not in p and "`deep-research`" not in p for p in prompts
        ), "disabled skill still appears in the worker's catalog"
        # coding-agents shows up as [unavailable] in the E2E (no satellite) — the name
        # stays listed; only the DISABLED skill does not appear.
        assert any("- **coding-agents**" in p for p in prompts), "as outras continuam"

        # --- turning back on returns it ---------------------------------------------------
        async with gw.client(user_token) as user:
            on = await user.put("/api/skills/deep-research/enabled", json={"enabled": True})
            assert on.status_code == 200
        gw.fake_calls.clear()
        async with gw.client(user_token) as user:
            await stream_chat(user, "last", model="platform-test")
        assert any("- **deep-research**" in p for p in _system_prompts(gw))

    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(600)
async def test_master_toggles_another_users_skill(tmp_path: Path):
    gw = await _start_gateway(tmp_path, seed_skills=SEED, tool_script=[{"content": "ok"}])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans",
                    json={"name": "std3", "quota_monthly_usd": 50.0, "gate_weekly_pct": 50},
                )
            ).json()
        user_token, email = await _accept_invitation(
            gw, "admin-off@corp.com", "pw-admin-off", plan["id"], master
        )
        uid = await _uid_of(gw, master, email)
        assert uid

        # a regular user does NOT change another's (there isn't even a route for it —
        # the PUT for another user_id is 401/403/404 by auth, not by scope).
        async with gw.client(user_token) as user:
            denied = await user.get("/admin/users")
            assert denied.status_code in (401, 403)

        async with gw.client(master) as m:
            off = await m.put(
                f"/admin/users/{uid}/skills/brainstorm", json={"enabled": False}
            )
            assert off.status_code == 200
            view = (await m.get(f"/admin/users/{uid}/skills")).json()
        assert {"name": "brainstorm", "enabled": False} in view["skills"]

        state_file = (
            gw.data_dir / "users" / uid / ".nexus-platform" / "capability-state.json"
        )
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["disabled_skills"] == ["brainstorm"]

        gw.fake_calls.clear()
        async with gw.client(user_token) as user:
            await stream_chat(user, "admin-off user turn", model="platform-test")
        assert all("brainstorm" not in p for p in _system_prompts(gw))
    finally:
        await _stop_gateway(gw)
