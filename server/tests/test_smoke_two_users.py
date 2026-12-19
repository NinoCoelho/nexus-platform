# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Smoke da fase 1 — critério de saída do plano §5: 2 usuários concorrentes.

Sobe gateway REAL (subprocesso uvicorn) + upstream LLM fake (uvicorn
in-process) + workers nexus reais (subprocessos spawnados pelo supervisor).

Matriz do brief: bootstrap, convites, 2 usuários em paralelo, isolamento,
ausência de tools locais no registry do worker, metering atribuído, fluxo
de quota (gate → reset → gate → resets esgotados), revogação em 1 clique,
convite one-time. Economia da quota (preço 30 $/Mtok, fake usage 6000
tokens/chamada): real ≈ $0.18, est (com prompt do nexus) ≈ $0.30/chamada;
quota mensal $2.00, gate semanal 25% ($0.50), reset libera $0.40 ≥ est.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import (
    FAKE_KEY_ENV,
    FAKE_UPSTREAM_KEY,
    GatewayProcess,
    free_port,
    serve_fake_llm,
    stop_fake_llm,
    stream_chat,
    wait_healthz,
)

REPLY = "fake-reply-ok"
TEAM_PLAN = {
    "name": "team",
    "quota_monthly_usd": 3.0,
    "gate_weekly_pct": 25,
    "resets_per_month": 1,
    "reset_release_pct": 20,
    "reset_source": "pool",
}
MONTHLY_PLAN = {
    "name": "monthly-only",
    "quota_monthly_usd": 3.0,
    "gate_weekly_pct": 100,
    "resets_per_month": 0,
    "reset_release_pct": 20,
    "reset_source": "pool",
}


async def _start_gateway(
    tmp_path: Path,
    idle_secs: int = 3600,
    sweep_secs: int = 5,
    tool_script=None,
    bridge_tools: list[str] | None = None,
    seed_skills: str | None = None,
) -> GatewayProcess:
    calls: list = []
    fake_server, fake_port = await serve_fake_llm(
        calls, upstream_key=FAKE_UPSTREAM_KEY, tool_script=tool_script
    )
    data_dir = tmp_path / "platform"
    data_dir.mkdir(parents=True, exist_ok=True)
    workers_extra = f'\nbridge_tools = "{",".join(bridge_tools)}"' if bridge_tools else ""
    seed_extra = f'\nseed_skills = "{seed_skills}"' if seed_skills else ""
    (data_dir / "platform.toml").write_text(
        f"""
[workers]
idle_secs = {idle_secs}
sweep_secs = {sweep_secs}
spawn_timeout_secs = 150{workers_extra}{seed_extra}

[[models]]
name = "platform-test"
base_url = "http://127.0.0.1:{fake_port}/v1"
api_key_env = "{FAKE_KEY_ENV}"
model = "fake-upstream"
input_price_per_mtok = 30.0
output_price_per_mtok = 30.0
default = true
""",
        encoding="utf-8",
    )
    port = free_port()
    env = os.environ.copy()
    env.update(
        {
            "NEXUS_PLATFORM_HOME": str(data_dir),
            "NEXUS_PLATFORM_GATEWAY_URL": f"http://127.0.0.1:{port}",
            FAKE_KEY_ENV: FAKE_UPSTREAM_KEY,
        }
    )
    log = open(tmp_path / "gateway.log", "wb")  # noqa: SIM115 — vive no teste
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        "nexus_platform_server.app:create_app",
        "--factory",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        env=env,
        stdout=log,
        stderr=log,
        cwd=str(Path(__file__).resolve().parents[3]),
    )
    gw = GatewayProcess(proc, port, data_dir)
    gw.fake_server = fake_server  # type: ignore[attr-defined]
    gw.fake_calls = calls  # type: ignore[attr-defined] — debug do E2E
    gw.fake_calls = calls  # type: ignore[attr-defined]
    await wait_healthz(gw.base, timeout=60)
    return gw


async def _stop_gateway(gw: GatewayProcess) -> None:
    gw.proc.send_signal(signal.SIGTERM)
    for _ in range(300):
        if gw.proc.returncode is not None:
            break
        await asyncio.sleep(0.2)
    if gw.proc.returncode is None:
        # SIGKILL no teto: o supervisor.shutdown() do lifespan não chegou a
        # rodar (ou foi interrompido) — os workers ficam órfãos (PPID 1),
        # exatamente o vazamento observado em 2026-12-13. O pid files do ipc
        # dir deste gateway são a fonte da verdade sobre o que ficou vivo.
        gw.proc.kill()
    await stop_fake_llm(gw.fake_server)  # type: ignore[attr-defined]
    from nexus_platform_server.orphans import reap_orphans

    reap_orphans(gw.data_dir / "ipc")


async def _user_id_for(gw: GatewayProcess, master_token: str, email: str) -> str:
    async with gw.client(master_token) as master:
        users = (await master.get("/admin/users")).json()
    for user in users:
        if user.get("email") == email:
            return str(user["id"])
    return ""


async def _master_session(gw: GatewayProcess) -> str:
    async with gw.client() as anon:
        boot = await anon.post(
            "/auth/bootstrap", json={"email": "master@corp.com", "password": "pw123456"}
        )
        if boot.status_code == 200:
            return str(boot.json()["token"])
        login = await anon.post(
            "/auth/login", json={"email": "master@corp.com", "password": "pw123456"}
        )
        return str(login.json()["token"])


async def _invite(
    gw: GatewayProcess, master_token: str, email: str, plan_spec: dict[str, Any]
) -> str:
    async with gw.client(master_token) as master:
        plan = await master.post("/admin/plans", json=plan_spec)
        assert plan.status_code == 200, plan.text
        invite = await master.post(
            "/admin/invites", json={"email": email, "plan_id": plan.json()["id"], "ttl_hours": 24}
        )
        assert invite.status_code == 200, invite.text
        return str(invite.json()["token"])


async def _ensure_sid(client: httpx.AsyncClient, sid: str) -> str:
    if sid:
        return sid
    listing = (await client.get("/api/sessions", params={"limit": 5})).json()
    if isinstance(listing, list) and listing:
        first = listing[0]
        if isinstance(first, dict) and first.get("id"):
            return str(first["id"])
    return ""


async def _chat_until_quota(
    client: httpx.AsyncClient, max_attempts: int = 14
) -> tuple[bool, str | None]:
    """Conversa até ver quota_exceeded nos frames. Retorna (bateu, gate)."""
    for attempt in range(max_attempts):
        frames, _sid = await stream_chat(client, f"mensagem {attempt}", model="platform-test")
        for frame in frames:
            text = json.dumps(frame, ensure_ascii=False)
            if "quota_exceeded" not in text:
                continue
            error = frame.get("error") or (frame.get("data") or {})
            detail = error.get("detail") if isinstance(error, dict) else None
            gate = detail.get("gate") if isinstance(detail, dict) else None
            if gate is None and "monthly" in text:
                gate = "monthly"
            if gate is None and "weekly" in text:
                gate = "weekly"
            return True, gate
    return False, None


async def test_smoke_two_concurrent_users(tmp_path: Path):
    gw = await _start_gateway(tmp_path)
    try:
        # --- 1. bootstrap master --------------------------------------------
        async with gw.client() as anon:
            assert (await anon.get("/auth/status")).json()["bootstrap_open"] is True
        master_token = await _master_session(gw)
        async with gw.client() as anon:
            assert (await anon.get("/auth/status")).json()["users"] == 1
            again = await anon.post(
                "/auth/bootstrap", json={"email": "other@corp.com", "password": "pw123456"}
            )
            assert again.status_code == 403  # bootstrap fechado

        # --- 2. convites + aceite CONCORRENTE dos dois usuários ---------------
        invite_a = await _invite(gw, master_token, "alice@corp.com", TEAM_PLAN)
        invite_b = await _invite(gw, master_token, "bob@corp.com", MONTHLY_PLAN)
        async with gw.client() as ca, gw.client() as cb:
            (ta, tb) = await asyncio.gather(
                ca.post("/auth/accept", json={"token": invite_a, "password": "pw-alice"}),
                cb.post("/auth/accept", json={"token": invite_b, "password": "pw-bob"}),
            )
        assert ta.status_code == 200 and tb.status_code == 200, (ta.text, tb.text)
        alice_token, bob_token = ta.json()["token"], tb.json()["token"]
        alice_uid = await _user_id_for(gw, master_token, "alice@corp.com")
        bob_uid = await _user_id_for(gw, master_token, "bob@corp.com")
        assert alice_uid and bob_uid and alice_uid != bob_uid

        # --- 3. turnos SIMULTÂNEOS + isolamento -------------------------------
        async with gw.client(alice_token) as alice, gw.client(bob_token) as bob:
            (frames_a, sid_a), (frames_b, sid_b) = await asyncio.gather(
                stream_chat(alice, "pergunta da alice", model="platform-test"),
                stream_chat(bob, "pergunta do bob", model="platform-test"),
            )
            sid_a = await _ensure_sid(alice, sid_a)
            sid_b = await _ensure_sid(bob, sid_b)
        assert sid_a and sid_b and sid_a != sid_b
        assert "fake-reply" in json.dumps(frames_a, ensure_ascii=False), json.dumps(frames_a)[:600]
        assert "fake-reply" in json.dumps(frames_b, ensure_ascii=False), json.dumps(frames_b)[:600]

        async with gw.client(alice_token) as alice, gw.client(bob_token) as bob:
            sessions_a = (await alice.get("/api/sessions", params={"limit": 20})).json()
            sessions_b = (await bob.get("/api/sessions", params={"limit": 20})).json()
            ids_a = {s["id"] for s in sessions_a if isinstance(s, dict) and "id" in s}
            ids_b = {s["id"] for s in sessions_b if isinstance(s, dict) and "id" in s}
            assert sid_a in ids_a and sid_b not in ids_a
            assert sid_b in ids_b and sid_a not in ids_b
            cross = await alice.get(f"/api/sessions/{sid_b}")
            assert cross.status_code in (404, 400)

        # --- 4. ausência de tools locais no registry do worker ----------------
        registry_file = gw.data_dir / "ipc" / f"{alice_uid}.registry.json"
        for _ in range(120):
            if registry_file.exists() and json.loads(registry_file.read_text())["tools"]:
                break
            await asyncio.sleep(0.5)
        assert registry_file.exists(), "worker não escreveu diagnósticos de registry"
        tools = json.loads(registry_file.read_text())["tools"]
        from nexus_platform_worker.local_tools import LOCAL_TOOLS

        leaked = LOCAL_TOOLS & set(tools)
        assert not leaked, f"tools locais vazaram no worker do servidor: {leaked}"
        assert "history_recall" in tools  # tool de servidor presente em todo build

        # --- 5. instance token obrigatório (nunca confia em X-User-Id) --------
        async with gw.client() as anon:
            r = await anon.post(
                "/internal/llm/v1/chat/completions",
                json={"model": "platform-test", "messages": [{"role": "user", "content": "x"}]},
                headers={"X-User-Id": alice_uid},
            )
            assert r.status_code == 401

        # --- 6. metering atribuído por usuário --------------------------------
        async with gw.client(master_token) as master:
            usage = (await master.get("/admin/usage")).json()
            rows = {row["user_id"]: row for row in usage["rows"]}
            assert alice_uid in rows and bob_uid in rows
            assert rows[alice_uid]["cost_usd"] > 0 and rows[bob_uid]["cost_usd"] > 0

        # --- 7. quota da alice: gate semanal → reset destrava → esgota --------
        async with gw.client(alice_token) as alice:
            hit, gate = await _chat_until_quota(alice)
            assert hit, "alice deveria bater o gate semanal"
            assert gate == "weekly"
            snap = (await alice.get("/quota")).json()
            assert snap["resets_left"] == 1
            reset = await alice.post("/quota/reset")
            assert reset.status_code == 200, reset.text
            assert reset.json()["released_usd"] == pytest.approx(0.60)  # 20% × $3.00
            # o reset DESTRVAVA: pelo menos a primeira chamada do turno passa
            frames, _ = await stream_chat(alice, "apos reset", model="platform-test")
            assert "fake-reply" in json.dumps(frames, ensure_ascii=False), json.dumps(frames)[:400]
            hit2, gate2 = await _chat_until_quota(alice)
            assert hit2 and gate2 in ("weekly", "monthly")
            denied = await alice.post("/quota/reset")
            assert denied.status_code == 409
            assert denied.json()["code"] == "quota_reset_resets_exhausted"

        # --- 8. bob esgota o MÊS (gate 100% → rótulo monthly) ------------------
        async with gw.client(bob_token) as bob:
            hit, gate = await _chat_until_quota(bob)
            assert hit, "bob deveria bater a quota mensal"
            assert gate == "monthly"
            snap = (await bob.get("/quota")).json()
            assert snap["unlimited"] is False
            assert snap["consumed_usd"] <= snap["allowance_usd"] + 0.40

        # --- 9. revogação de sessão em 1 clique --------------------------------
        async with gw.client(master_token) as master:
            sessions = (
                await master.get("/admin/sessions", params={"user_id": alice_uid})
            ).json()
            target = sessions[0]["id"]
            revoked = await master.delete(f"/admin/sessions/{target}")
            assert revoked.json()["revoked"] is True
        async with gw.client(alice_token) as alice:
            r = await alice.get("/api/sessions")
            assert r.status_code == 401  # JWT curto + revogação ⇒ morto na hora

        # --- 10. convite one-time ----------------------------------------------
        async with gw.client() as anon:
            reused = await anon.post(
                "/auth/accept", json={"token": invite_a, "password": "outra"}
            )
            assert reused.status_code == 400
    finally:
        await _stop_gateway(gw)


async def test_worker_idle_eviction_respects_open_streams(tmp_path: Path):
    """Spawn on-demand, graceful drain com SSE aberto, evicção por idle, re-spawn."""
    gw = await _start_gateway(tmp_path, idle_secs=6, sweep_secs=2)
    try:
        master_token = await _master_session(gw)
        invite = await _invite(gw, master_token, "evict@corp.com", TEAM_PLAN)
        async with gw.client() as anon:
            accepted = await anon.post(
                "/auth/accept", json={"token": invite, "password": "pw-evict"}
            )
        assert accepted.status_code == 200, accepted.text
        user_token = accepted.json()["token"]
        uid = await _user_id_for(gw, master_token, "evict@corp.com")

        async def workers_alive() -> bool:
            async with gw.client(master_token) as master:
                workers = (await master.get("/admin/workers")).json()
            return any(w["user_id"] == uid and w["alive"] for w in workers)

        async with gw.client(user_token) as user:
            frames, sid = await stream_chat(user, "acorda worker", model="platform-test")
            sid = await _ensure_sid(user, sid)
            assert sid
            assert await workers_alive(), "worker não subiu on-demand"

            # SSE aberto ⇒ graceful drain: não evicta mesmo após idle window
            async with user.stream("GET", f"/api/chat/{sid}/events") as _stream:
                await asyncio.sleep(12)
                assert await workers_alive(), "worker evictado com SSE aberto (drain falhou)"

            # fechou + idle ⇒ evictado
            for _ in range(40):
                await asyncio.sleep(1)
                if not await workers_alive():
                    break
            assert not await workers_alive(), "worker não foi evictado após idle"

            # re-spawn on-demand
            frames, sid2 = await stream_chat(user, "de novo", model="platform-test")
            assert sid2 or "fake-reply" in json.dumps(frames, ensure_ascii=False)
            # o turno SERVIDO prova o on-demand; o listing tolera corrida de
            # agendamento sob carga (janela de 10s)
            for _ in range(10):
                if await workers_alive():
                    break
                await asyncio.sleep(1)
            assert await workers_alive(), "worker não voltou ao admin após re-spawn"
    finally:
        await _stop_gateway(gw)


def _pid_alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return False  # EPERM seria 'vivo', mas o pid é filho deste teste


def _wait_pid_gone(pid: int, timeout: float = 8.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.mark.timeout(300)
async def test_gateway_sigkill_leaves_no_orphan_workers(tmp_path: Path):
    """Vazamento de workers PPID 1 (observado 2026-12-13): quando o gateway é
    morto SEM shutdown gracioso (SIGKILL no teto do teardown / crash),
    ``supervisor.shutdown()`` não roda e os workers ficam órfãos. O teardown
    reapa os pid files do gateway morto — prova determinística dos dois
    lados: o worker sobrevive ao kill do gateway (o vazamento) e o reap do
    teardown o mata."""
    from nexus_platform_server.orphans import reap_orphans

    gw = await _start_gateway(tmp_path, tool_script=[{"content": "ok"}])
    ipc_dir = gw.data_dir / "ipc"
    try:
        master_token = await _master_session(gw)
        async with gw.client(master_token) as master:
            await stream_chat(master, "acorda worker", model="platform-test")

        pid_files = list(ipc_dir.glob("*.pid"))
        assert pid_files, "worker não deixou pid file"
        pid = int(pid_files[0].read_text(encoding="utf-8").strip())
        assert _pid_alive(pid), "worker não está vivo após o turno"

        # O caminho que vaza: gateway morto SEM shutdown (SIGKILL direto).
        gw.proc.kill()
        await gw.proc.wait()
        await stop_fake_llm(gw.fake_server)  # type: ignore[attr-defined]

        # O worker sobrevive órfão (reparented para init/launchd)…
        assert _pid_alive(pid), (
            "worker morreu sozinho — o cenário de vazamento não se reproduziu"
        )

        # …e o reap do teardown o mata (SIGTERM → carência → SIGKILL).
        reap_orphans(ipc_dir)
        assert _wait_pid_gone(pid), "reap do teardown não matou o worker órfão"
    finally:
        # Se o teste falhou antes do reap, não deixar órfão para trás.
        reap_orphans(ipc_dir)
