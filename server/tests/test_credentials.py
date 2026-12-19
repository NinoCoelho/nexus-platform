# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§7.1 — service credentials: escopos org/user, grants (usuário/plano/skill),
valores write-only (nunca retornados por API, nem ao master), resolução do
set entitulado (privadas ∪ org por usuário ∪ org por plano ∪ org por skill).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from test_e2e_bloco_a import _master_token
from test_smoke_two_users import _start_gateway, _stop_gateway


@pytest.mark.timeout(300)
async def test_service_credentials(tmp_path: Path) -> None:
    gw = await _start_gateway(tmp_path)
    try:
        master = await _master_token(gw)

        # usuário alvo do grant direto: plano + convite + accept ANTES do lookup
        async with gw.client(master) as m:
            plan = (
                await m.post("/admin/plans", json={"name": "corp", "quota_monthly_usd": 5.0})
            ).json()
            inv = (
                await m.post(
                    "/admin/invites", json={"email": "dev@corp.com", "plan_id": plan["id"]}
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw123"}
            )
        dev = acc.json()["token"]

        # master cria credencial org + grants (usuário direto + skill)
        async with gw.client(master) as m:
            r = await m.put(
                "/admin/credentials/service",
                json={"name": "jira-token", "value": "sekret-jira-123", "kind": "token"},
            )
            assert r.status_code == 200
            cred_id = r.json()["id"]

            users = (await m.get("/admin/users")).json()
            dev_uid = next(u["id"] for u in users if u["email"] == "dev@corp.com")
            await m.put(
                f"/admin/credentials/service/{cred_id}/grants",
                json={
                    "grants": [
                        {"subject_type": "user", "subject_id": dev_uid},
                        {"subject_type": "skill", "subject_id": "pesquisa-web"},
                    ]
                },
            )

            # credencial org por PLANO
            r = await m.put(
                "/admin/credentials/service",
                json={"name": "smtp-relay", "value": "smtp-secret", "kind": "secret"},
            )
            plan_cred_id = r.json()["id"]
            await m.put(
                f"/admin/credentials/service/{plan_cred_id}/grants",
                json={"grants": [{"subject_type": "plan", "subject_id": plan["id"]}]},
            )

        # usuário vê: org por grant direto + org por plano
        async with gw.client(dev) as m:
            listed = (await m.get("/api/credentials")).json()
            names = {c["name"] for c in listed}
            assert "jira-token" in names, f"grant direto faltou: {names}"
            assert "smtp-relay" in names, "grant por plano faltou"
            origins = {c["name"]: c["origin"] for c in listed}
            assert origins["jira-token"] == "org"
            # write-only: NENHUM campo carrega o valor
            dumped = str(listed)
            assert "sekret-jira-123" not in dumped and "smtp-secret" not in dumped

            # credencial PRIVADA do usuário
            r = await m.post(
                "/api/credentials",
                json={"name": "minha-openai", "value": "sk-user-private", "kind": "api-key"},
            )
            assert r.status_code == 201
            mine_id = r.json()["id"]
            listed = (await m.get("/api/credentials")).json()
            mine = next(c for c in listed if c["name"] == "minha-openai")
            assert mine["origin"] == "user" and "sk-user-private" not in str(listed)

            # editar substitui (nunca lê de volta)
            r = await m.patch(
                f"/api/credentials/{mine_id}",
                json={"name": "minha-openai", "value": "sk-rotated", "kind": "api-key"},
            )
            assert r.status_code == 200

        # master NÃO lê valores (write-only p/ todos) e vê os grants
        async with gw.client(master) as m:
            org = (await m.get("/admin/credentials/service")).json()
            jira = next(c for c in org if c["name"] == "jira-token")
            assert "sekret-jira-123" not in str(org)
            subjects = {(g["subject_type"], g["subject_id"]) for g in jira["grants"]}
            assert ("user", dev_uid) in subjects and ("skill", "pesquisa-web") in subjects

        # isolamento: outro usuário sem grant NÃO vê jira-token
        plan2 = None
        async with gw.client(master) as m:
            plan2 = (
                await m.post("/admin/plans", json={"name": "outro", "quota_monthly_usd": 5.0})
            ).json()
            inv2 = (
                await m.post(
                    "/admin/invites", json={"email": "sem@grant.com", "plan_id": plan2["id"]}
                )
            ).json()
        async with gw.client() as anon:
            acc2 = await anon.post(
                "/auth/accept", json={"token": inv2["token"], "password": "pw123"}
            )
        async with gw.client(acc2.json()["token"]) as m:
            names = {c["name"] for c in (await m.get("/api/credentials")).json()}
            assert "jira-token" not in names
            assert "smtp-relay" not in names  # plano diferente

        # ---- store: roundtrip Fernet + resolve p/ injeção no spawn ----------
        store = None
        conn = __import__("sqlite3").connect(str(gw.data_dir / "platform.db"))
        try:
            row = conn.execute(
                "SELECT value_enc FROM credentials WHERE name='jira-token'"
            ).fetchone()
            assert row is not None
            from nexus_platform_server.security import fernet_for

            secret = (gw.data_dir / "jwt_secret").read_text(encoding="utf-8").strip()
            assert fernet_for(secret).decrypt(row[0].encode("utf-8")).decode() == "sekret-jira-123"
            enc_row = conn.execute(
                "SELECT value_enc FROM credentials WHERE name='minha-openai'"
            ).fetchone()
            assert fernet_for(secret).decrypt(enc_row[0].encode("utf-8")).decode() == "sk-rotated"
        finally:
            conn.close()

        # env names derivados dos nomes (supervisor §7.1)
        def env_name(name: str) -> str:
            return "NEXUS_PLATFORM_CRED_" + "".join(
                ch if ch.isalnum() else "_" for ch in name
            ).upper()

        assert env_name("jira-token") == "NEXUS_PLATFORM_CRED_JIRA_TOKEN"
        assert env_name("minha.openai") == "NEXUS_PLATFORM_CRED_MINHA_OPENAI"
    finally:
        await _stop_gateway(gw)


def test_worker_recebe_credencial_criada_depois_do_spawn(tmp_path):
    """Credencial criada/revogada depois do spawn chega ao worker vivo sem reiniciar."""
    import asyncio
    from types import SimpleNamespace

    from nexus_platform_server.supervisor import WorkerSupervisor
    from nexus_platform_server.spawn_env import entitled_credential_values  # noqa: F401 — contrato

    state = {"rows": [], "puts": []}

    class _Store:
        def get_user(self, uid):
            return {"id": uid, "plan_id": "p"}

        def resolve_credentials_for_user(self, user):
            return list(state["rows"])

    class _Client:
        async def put(self, path, json, timeout):
            state["puts"].append((path, json))
            return SimpleNamespace(status_code=200)

    sup = WorkerSupervisor.__new__(WorkerSupervisor)
    sup._store = _Store()
    sup._config = SimpleNamespace()
    handle = SimpleNamespace(user_id="u1", client=_Client(), cred_fingerprint=None)
    sup._cred_fingerprint(  # primeira impressão = spawn sem credenciais
        "u1"
    )
    handle.cred_fingerprint = sup._cred_fingerprint("u1")

    import nexus_platform_server.supervisor as sv

    sv_values = {"NEXUS_PLATFORM_CRED_X": "v"}
    orig = sv.entitled_credential_values
    sv.entitled_credential_values = lambda *_a, **_k: dict(sv_values)
    try:
        # nada mudou → sem push
        asyncio.run(sup._reconcile_credentials(handle))
        assert state["puts"] == []
        # credencial criada depois do spawn → push
        state["rows"].append({"id": "c1", "updated_at": "t1"})
        asyncio.run(sup._reconcile_credentials(handle))
        assert state["puts"] == [("/internal/credentials", {"values": sv_values})]
        # idempotente
        asyncio.run(sup._reconcile_credentials(handle))
        assert len(state["puts"]) == 1
        # revogada → novo push (com o set vazio)
        state["rows"].clear()
        sv_values.clear()
        asyncio.run(sup._reconcile_credentials(handle))
        assert state["puts"][-1][1] == {"values": {}}
    finally:
        sv.entitled_credential_values = orig
