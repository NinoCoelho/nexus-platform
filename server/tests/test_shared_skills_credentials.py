# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skills shared by reference: owner edits reach the consumer, and skill-granted
credentials cover skills delivered by sharing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import make_config
from nexus_platform_server import shared_skills as SS
from nexus_platform_server.app import create_app
from nexus_platform_server.supervisor import WorkerSupervisor

SKILL = "leads2b-crm-api"


@pytest.fixture
def platform(tmp_path: Path):
    p = create_app(make_config(tmp_path / "platform")).state.platform
    p.store.create_plan("ops", "Ops", None, 25, 0, 20, "pool", json.dumps({}))
    p.store.create_plan("other", "Other", None, 25, 0, 20, "pool", json.dumps({}))
    return p


def _write_skill(owner: dict, requires: str) -> Path:
    d = SS.skill_dir(str(owner["home_path"]), SKILL)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {SKILL}\ndescription: crm\nrequires_keys:\n  - name: {requires}\n---\nbody\n",
        encoding="utf-8",
    )
    return d / "SKILL.md"


def _share_with_group(p, owner: dict, group: str) -> None:
    p.store.create_shared_skill("sk1", owner["id"], SKILL)
    p.store.put_shared_skill_grant("sk1", "group", group, owner["id"])


def test_owner_edit_changes_overlay_and_repushes(platform):
    p = platform
    owner = p.auth.create_user("o@x.com", "pw123456", role="user", plan_id="ops")
    user = p.auth.create_user("u@x.com", "pw123456", role="user", plan_id="ops")
    skill_md = _write_skill(owner, "LEADS2B_API_KEY")
    _share_with_group(p, owner, "ops")

    before = SS.source_overlay(p.store, user)
    assert SKILL in before
    # the owner fixes the key name (different size) — same path, same owner
    skill_md.write_text(skill_md.read_text(encoding="utf-8").replace("LEADS2B_", "LEADS2BE_"), encoding="utf-8")
    after = SS.source_overlay(p.store, user)
    assert after[SKILL]["path"] == before[SKILL]["path"]
    assert SS.fingerprint(after) != SS.fingerprint(before)

    puts: list = []

    class _Client:
        async def put(self, path, json, timeout):
            puts.append((path, json))
            return SimpleNamespace(status_code=200)

    sup = WorkerSupervisor.__new__(WorkerSupervisor)
    sup._store = p.store
    handle = SimpleNamespace(user_id=user["id"], client=_Client(), skills_fingerprint=SS.fingerprint(before))
    asyncio.run(sup._reconcile_shared_skills(handle))
    assert len(puts) == 1 and puts[0][0] == "/internal/shared-skills"
    assert puts[0][1]["skills"][SKILL]["v"] == after[SKILL]["v"]
    asyncio.run(sup._reconcile_shared_skills(handle))  # idempotent
    assert len(puts) == 1


def test_skill_granted_credential_reaches_shared_skill_recipient_only(platform):
    p = platform
    owner = p.auth.create_user("o@x.com", "pw123456", role="user", plan_id="ops")
    recipient = p.auth.create_user("r@x.com", "pw123456", role="user", plan_id="ops")
    stranger = p.auth.create_user("s@x.com", "pw123456", role="user", plan_id="other")
    _write_skill(owner, "LEADS2BE_API_KEY")
    _share_with_group(p, owner, "ops")
    cred = p.store.upsert_credential("cred-1", "org", "__org__", "LEADS2BE_API_KEY", "enc", "api-key")
    p.store.set_credential_grants(cred, [{"subject_type": "skill", "subject_id": SKILL}])

    names = lambda u: {c["name"] for c in p.store.resolve_credentials_for_user(u)}  # noqa: E731
    assert names(recipient) == {"LEADS2BE_API_KEY"}
    assert names(stranger) == set()
    # the owner never "receives" their own share through this path
    assert names(owner) == set()
