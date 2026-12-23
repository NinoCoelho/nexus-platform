# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Server wiring of the workflow service: the agent-stage callback.

Regression: ``agent_turn`` returned ``result.final_reply`` (a *method* on
``TurnResult``) instead of calling it, so every agent stage failed with
``TypeError: expected string or bytes-like object, got 'method'``.
"""

from __future__ import annotations

from types import SimpleNamespace

from platform_core.server import workflow_wiring
from platform_core.server.services import background_turn
from platform_core.server.services.background_turn import TurnResult

WF = """
id: assess
triggers: [{type: manual}]
stages:
  - {id: think, type: agent, goal: "Assess ${trigger.input.vendor}"}
"""


class _Sessions:
    """Just enough of the session store for ``agent_turn``."""

    def __init__(self, db_path=None) -> None:
        self.created: list[dict] = []
        self.hidden: list[str] = []
        self._db_path = db_path

    def create(self, *, context: str, origin: dict, project_id: str | None = None):
        self.created.append({"context": context, "origin": origin, "project_id": project_id})
        return SimpleNamespace(id=f"s{len(self.created)}")

    def mark_hidden(self, sid: str, hidden: bool = True) -> None:
        self.hidden.append(sid)

    def publish(self, *a, **kw) -> None:  # gate notifications, unused here
        pass


async def test_agent_stage_returns_the_final_reply_text(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    monkeypatch.setattr("platform_core.home._ROOT", tmp_path)

    seen: dict = {}

    async def fake_turn(**kwargs):
        seen.update(kwargs)
        return TurnResult(status="completed", accumulated_text="draft…\nFinal answer: LOW risk")

    monkeypatch.setattr(background_turn, "run_background_turn", fake_turn)

    sessions = _Sessions()
    app = SimpleNamespace(state=SimpleNamespace())
    agent = SimpleNamespace(_loom=SimpleNamespace(_tools=None), _handlers=SimpleNamespace())
    svc = workflow_wiring.start_workflows(app, agent, sessions)
    assert svc is not None
    try:
        svc.save("assess", WF)
        res = await svc.run("assess", {"type": "manual", "input": {"vendor": "Acme"}}, wait=True)
        st = svc.status(res["run_id"], outputs=True)
    finally:
        workflow_wiring.set_service(None)

    assert st["status"] == "COMPLETED", st
    assert seen["seed_message"] == "Assess Acme"
    assert seen["job_type"] == "workflow"
    assert sessions.created[0]["origin"]["kind"] == "workflow"
    stage = st["stages"]["think"]
    assert stage["status"] == "COMPLETED", stage
    assert stage["output"]["text"].endswith("LOW risk"), stage


WF_BOT = """
id: assess
triggers: [{type: manual}]
stages:
  - {id: think, type: agent, goal: "Assess", bot: BOTID}
"""


async def _run_with_bot(tmp_path, monkeypatch, bot_id, fake_turn):
    from platform_core.server.project_store import ProjectStore

    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    monkeypatch.setattr("platform_core.home._ROOT", tmp_path)
    monkeypatch.setattr(background_turn, "run_background_turn", fake_turn)
    import sqlite3

    from platform_core.server.session_store.schema import _PROJECTS_SCHEMA

    db = tmp_path / "sessions.db"
    conn = sqlite3.connect(db)
    conn.executescript(_PROJECTS_SCHEMA)
    for col in ("model", "main_session_id"):
        conn.execute(f"ALTER TABLE projects ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, project_id TEXT,"
                 " hidden INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0)")
    conn.commit()
    conn.close()
    store = ProjectStore(db)
    proj = store.create(name="CFO", model="big-model")
    sessions = _Sessions(db)
    app = SimpleNamespace(state=SimpleNamespace())
    agent = SimpleNamespace(_loom=SimpleNamespace(_tools=None), _handlers=SimpleNamespace())
    svc = workflow_wiring.start_workflows(app, agent, sessions)
    try:
        svc.save("assess", WF_BOT.replace("BOTID", proj.id if bot_id == "real" else bot_id))
        res = await svc.run("assess", {"type": "manual", "input": {}}, wait=True)
        st = svc.status(res["run_id"], outputs=True)
    finally:
        workflow_wiring.set_service(None)
    return st, sessions, proj


async def test_agent_stage_with_bot_runs_hidden_session_as_that_bot(tmp_path, monkeypatch):
    seen: dict = {}

    async def fake_turn(**kwargs):
        seen.update(kwargs)
        return TurnResult(status="done", accumulated_text="ok")

    st, sessions, proj = await _run_with_bot(tmp_path, monkeypatch, "real", fake_turn)
    out = st["stages"]["think"]["output"]
    assert st["status"] == "COMPLETED", st
    assert out == {"text": "ok", "session_id": "s1", "bot": proj.id, "model": "big-model"}
    assert sessions.created[0]["project_id"] == proj.id
    assert sessions.hidden == ["s1"]
    assert seen["model_id"] == "big-model"


async def test_agent_stage_unknown_bot_fails_clearly(tmp_path, monkeypatch):
    async def fake_turn(**kwargs):
        raise AssertionError("must not run")

    st, sessions, _ = await _run_with_bot(tmp_path, monkeypatch, "ghost", fake_turn)
    assert st["stages"]["think"]["status"] == "FAILED"
    assert "unknown bot 'ghost'" in st["stages"]["think"]["error"]
    assert sessions.created == []


async def test_failed_agent_turn_keeps_session_id(tmp_path, monkeypatch):
    async def fake_turn(**kwargs):
        raise RuntimeError("boom")

    st, sessions, proj = await _run_with_bot(tmp_path, monkeypatch, "real", fake_turn)
    stage = st["stages"]["think"]
    assert stage["status"] == "FAILED" and "boom" in stage["error"]
    assert stage["session_id"] == "s1"


WF_PIN = """
id: pinned
triggers: [{type: manual}]
stages:
  - {id: think, type: agent, goal: "Assess", model: stage-model, reasoning: high}
  - {id: plain, type: agent, goal: "Again", run_after: [think]}
"""


async def test_agent_stage_model_and_reasoning_precedence(tmp_path, monkeypatch):
    """stage > [workflows] global > nothing (the runner then applies [agent].background_reasoning)."""
    from platform_core.config_schema import NexusConfig, WorkflowsConfig

    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    monkeypatch.setattr("platform_core.home._ROOT", tmp_path)
    cfg = NexusConfig(workflows=WorkflowsConfig(default_model="global-model", reasoning="low"))
    monkeypatch.setattr("platform_core.config_file.load_cached", lambda: cfg)
    calls: list[dict] = []

    async def fake_turn(**kwargs):
        calls.append(kwargs)
        return TurnResult(status="done", accumulated_text="ok")

    monkeypatch.setattr(background_turn, "run_background_turn", fake_turn)
    app = SimpleNamespace(state=SimpleNamespace())
    agent = SimpleNamespace(_loom=SimpleNamespace(_tools=None), _handlers=SimpleNamespace())
    svc = workflow_wiring.start_workflows(app, agent, _Sessions())
    try:
        svc.save("pinned", WF_PIN)
        res = await svc.run("pinned", {"type": "manual", "input": {}}, wait=True)
        st = svc.status(res["run_id"], outputs=True)
    finally:
        workflow_wiring.set_service(None)
    assert st["status"] == "COMPLETED", st
    assert (calls[0]["model_id"], calls[0]["reasoning"]) == ("stage-model", "high")
    assert (calls[1]["model_id"], calls[1]["reasoning"]) == ("global-model", "low")
    assert st["stages"]["think"]["output"]["reasoning"] == "high"


def test_background_turn_reasoning_defaults_to_medium(monkeypatch):
    from platform_core.config_schema import NexusConfig

    cfg = NexusConfig()
    monkeypatch.setattr("platform_core.config_file.load_cached", lambda: cfg)
    eff = background_turn._effective_reasoning
    assert eff(None) == "medium"  # the stable floor, never "unset"
    assert eff("high") == "high"
    assert eff("auto") == "auto"  # explicit opt-out is respected
    assert eff("bogus") == "medium"
    cfg.agent.background_reasoning = "high"
    assert eff(None) == "high"
