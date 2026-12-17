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

    def __init__(self) -> None:
        self.created: list[dict] = []

    def create(self, *, context: str, origin: dict):
        self.created.append({"context": context, "origin": origin})
        return SimpleNamespace(id=f"s{len(self.created)}")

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
