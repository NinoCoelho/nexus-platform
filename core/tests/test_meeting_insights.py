"""Meeting insights: topic lock, pause detection, tolerant JSON, dedupe, drafts (fake model, fake clock)."""

import json

import pytest

from platform_core.meeting.insights import (
    CATALOG,
    InsightEngine,
    TopicTracker,
    parse_insights,
    parse_json,
    slugify,
)


def test_topic_locks_after_three_consecutive_confirmations():
    t = TopicTracker()
    t.update("Quebra-gelo", False)
    for _ in range(2):
        t.update("Quebra-gelo", True)
    assert not t.locked
    t.update("Migração do ERP", False)  # a change restarts the count
    assert (t.topic, t.confirmed, t.locked) == ("Migração do ERP", 0, False)
    for _ in range(3):
        t.update("Migração do ERP", True)
    assert t.locked
    t.update("Outra coisa", False)  # locked: no more changes
    assert t.topic == "Migração do ERP"


def test_json_is_taken_from_fences_and_prose_and_garbage_is_ignored():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Claro! {"a": 2} pronto') == {"a": 2}
    assert parse_json("nada") == {} and parse_json("") == {} and parse_json("{bad") == {}


def test_insights_are_validated_deduped_and_capped():
    shown: set[str] = set()
    raw = json.dumps({
        "insights": [
            {"kind": "acronym", "title": "SLA", "body": "Acordo de nível de serviço"},
            {"kind": "bogus", "title": "Risco X", "body": "texto"},
            {"kind": "term", "title": "sla", "body": "duplicado"},
            {"title": "", "body": "sem título"},
            "lixo",
        ],
        "actions": [{"label": "Fluxo", "prompt": "desenhe"}, {"label": "", "prompt": "x"}, 3],
    })
    cards, actions = parse_insights(raw, shown)
    assert [c["title"] for c in cards] == ["SLA", "Risco X"]
    assert cards[1]["kind"] == "suggestion"
    assert actions == [{"label": "Fluxo", "prompt": "desenhe"}]
    assert parse_insights(raw, shown)[0] == []  # already shown
    assert parse_insights('{"insights": []}', set())[1] is None  # no "actions" key: the screen keeps its buttons
    assert parse_insights('{"actions": []}', set())[1] == []  # explicit empty: nothing fits now
    _, acts = parse_insights('{"actions": [{"label":"Fluxo","prompt":"x"},{"label":"fluxo","prompt":"y"},{"label":"Glossário","prompt":"z"}]}', set(), {"glossário"})
    assert [a["label"] for a in acts] == ["Fluxo"]  # deduped and the rejected one is dropped


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def _engine(replies):
    clock, events, calls = Clock(), [], []

    async def complete(system, user, fast):
        calls.append((system, user, fast))
        return replies.pop(0)

    async def emit(ev):
        events.append(ev)

    return InsightEngine(complete, emit, "pt", clock), clock, events, calls


async def test_pause_needs_words_silence_and_the_switch_on():
    eng, clock, events, calls = _engine([json.dumps({"insights": [{"kind": "term", "title": "Kanban", "body": "quadro"}]})])
    eng.feed("Outros: " + "palavra " * 40)
    clock.t += 30
    assert not eng.due_pause()  # off by default
    await eng.set_enabled(True)
    assert not eng.due_pause()  # what was said before the switch is not news
    eng.feed("Outros: " + "palavra " * 40)
    assert not eng.due_pause()  # still talking
    clock.t += 9
    assert not eng.due_pause()  # min gap since the switch-on
    clock.t += 15
    assert eng.due_pause()
    await eng._insights()
    assert events[-1]["type"] == "insights" and events[-1]["items"][0]["title"] == "Kanban"
    assert calls[0][2] is True  # the cheap model
    eng.feed("Você: " + "x " * 5)
    clock.t += 60
    assert not eng.due_pause()  # too few new words


async def test_a_bad_reply_is_skipped_without_a_card():
    eng, clock, events, _ = _engine(["isso não é json"])
    await eng.set_enabled(True)
    eng.feed("a " * 40)
    clock.t += 60
    await eng._insights()
    assert [e["type"] for e in events] == ["insights_state"]
    assert not eng._busy


async def test_topic_round_emits_and_locks():
    same = json.dumps({"topic": "Roadmap", "same_as_previous": True})
    eng, clock, events, _ = _engine([json.dumps({"topic": "Roadmap", "same_as_previous": False}), same, same, same])
    eng.feed("Outros: vamos falar do roadmap")
    for _ in range(4):
        await eng._evaluate_topic()
    assert events[-1] == {"type": "topic", "topic": "Roadmap", "locked": True}


async def test_draft_uses_the_full_model_and_catalog_is_complete():
    eng, _, _, calls = _engine(["# Diagrama\n```mermaid\ngraph TD;A-->B\n```"])
    eng.feed("Outros: precisamos integrar A com B")
    assert "mermaid" in await eng.draft(CATALOG["architecture"])
    assert calls[0][2] is False and "integrar A com B" in calls[0][1]
    assert {"architecture", "business_flow", "solution", "use_case_diagram", "use_cases"} <= set(CATALOG)
    assert slugify("Fluxo de negócio!") == "fluxo-de-negocio"


async def test_rejections_and_requests_reach_the_model_and_the_button_list_is_replaced():
    eng, clock, events, calls = _engine([
        json.dumps({"insights": [], "actions": [{"label": "Fluxo de negócio", "prompt": "p1"}, {"label": "Riscos", "prompt": "p2"}]}),
        json.dumps({"insights": [], "actions": [{"label": "Riscos", "prompt": "p2"}, {"label": "Fluxo de negócio", "prompt": "p1"}, {"label": "Glossário", "prompt": "p3"}]}),
    ])
    await eng.set_enabled(True)
    eng.feed("Outros: " + "x " * 40)
    clock.t += 60
    await eng._insights()
    assert [a["label"] for a in events[-1]["actions"]] == ["Fluxo de negócio", "Riscos"]
    eng.reject("Riscos")
    eng.done.append("Fluxo de negócio")
    eng.refresh()  # "other insights now": no pause needed, nothing new said
    await eng._insights()
    assert "Riscos" in calls[1][1] and "Fluxo de negócio" in calls[1][1]  # told as negatives / already requested
    assert [a["label"] for a in events[-1]["actions"]] == ["Glossário"]  # blocked ones filtered even if the model repeats them
    assert eng.actions == events[-1]["actions"]


# ---- final report -------------------------------------------------------------------------------------------------

from platform_core import vault as _vault  # noqa: E402
from platform_core.meeting import report as rp  # noqa: E402


@pytest.fixture
def vault_root(tmp_path, monkeypatch):
    monkeypatch.setattr(_vault, "_VAULT_ROOT", tmp_path)
    monkeypatch.setattr(_vault, "_post_write_hooks", lambda rel, content: None)
    monkeypatch.setattr("platform_core.vault_history.record", lambda *a, **k: None, raising=False)
    return tmp_path


async def test_report_uses_the_users_template_and_files_a_note(vault_root):
    from platform_core import vault

    rp.ensure_template()
    assert "Itens de ação" in vault.resolve_path(rp.TEMPLATE_PATH).read_text(encoding="utf-8")
    vault.write_file(rp.TEMPLATE_PATH, "---\nx: 1\n---\nSó escreva: ATA de {{title}} sobre {{topic}} ({{duration}}).")
    rp.ensure_template()  # never overwrites what the user edited
    seen = {}

    async def complete(system, user, fast):
        seen.update(system=system, user=user, fast=fast)
        return "# ATA\n\n| Ação | Responsável |\n|---|---|\n| Enviar proposta | Ana |"

    rel = await rp.generate(
        complete, meeting_id="2026-12-21-1000", folder="meetings/2026-12-21-1000", title="Kickoff", topic="ERP",
        transcript="[00:00:01] **Outros:** vamos enviar a proposta\n" * 4, lines=4, elapsed=1900,
        artifacts=[("Glossário", "meetings/2026-12-21-1000/artifacts/glossario-9.md")],
    )
    assert rel == "meetings/2026-12-21-1000/note.md"
    assert "ATA de Kickoff sobre ERP (31 min)" in seen["system"] and "x: 1" not in seen["system"]
    assert seen["fast"] is False and "glossario-9.md" in seen["user"]
    note = vault.resolve_path(rel).read_text(encoding="utf-8")
    assert note.startswith("---\ntype: meeting-note") and "Enviar proposta" in note
    assert "[Transcrição](transcript.md)" in note and "(artifacts/glossario-9.md)" in note


async def test_a_tiny_meeting_gets_no_report_and_a_long_one_is_condensed(vault_root):
    async def boom(*_):
        raise AssertionError("must not be called")

    assert await rp.generate(boom, meeting_id="m", folder="meetings/m", title="", topic="", transcript="x", lines=2, elapsed=5, artifacts=[]) is None
    calls = []

    async def complete(system, user, fast):
        calls.append(fast)
        return "- fato"

    out = await rp.condense(complete, "palavra " * 20000)  # 160k chars
    assert calls and all(calls) and len(out) < 1000  # chunks go to the fast model
    assert await rp.condense(complete, "curto") == "curto"
