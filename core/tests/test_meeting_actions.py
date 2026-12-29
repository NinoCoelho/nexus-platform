"""Meeting action items → optional kanban cards / calendar events."""

import asyncio

import pytest

from platform_core.meeting import actions


def test_clean_items_drops_bad_dates_and_empties():
    out = actions.clean_items([
        {"title": "  Enviar proposta ", "owner": "Ana", "due": "2026-12-24", "context": "x"},
        {"title": "Sem data", "due": "sexta"},
        {"title": "Data impossível", "due": "2026-02-31"},
        {"title": ""},
        "lixo",
    ])
    assert [i["title"] for i in out] == ["Enviar proposta", "Sem data", "Data impossível"]
    assert out[0]["due"] == "2026-12-24" and out[1]["due"] is None and out[2]["due"] is None


def test_extract_tolerates_fences_and_failures():
    async def fenced(_s, _u, _f):
        return '```json\n[{"title": "Ligar para o cliente", "due": null}]\n```'

    async def boom(_s, _u, _f):
        raise RuntimeError("down")

    assert asyncio.run(actions.extract(fenced, "r", "2026-12-21"))[0]["title"] == "Ligar para o cliente"
    assert asyncio.run(actions.extract(boom, "r", "2026-12-21")) == []


def test_send_creates_cards_and_only_dated_events(monkeypatch):
    from platform_core import vault_calendar, vault_kanban

    cards, events = [], []
    monkeypatch.setattr(vault_kanban, "add_card", lambda *a, **k: cards.append(a))
    monkeypatch.setattr(vault_calendar, "add_event", lambda path, **kw: events.append((path, kw)))
    items = [{"title": "A", "due": "2026-12-24"}, {"title": "B"}]
    res = actions.send(items, "2026-12-21-1000", board="b.md", lane="l1", calendar="c.md")
    assert res == {"cards": 2, "events": 1, "errors": []}
    assert events[0][1]["start"] == "2026-12-24T00:00:00Z" and events[0][1]["all_day"] is True
    assert "reunião 2026-12-21-1000" in cards[0][3]


def test_send_without_destination_creates_nothing(monkeypatch):
    from platform_core import vault_kanban

    monkeypatch.setattr(vault_kanban, "add_card", lambda *a, **k: pytest.fail("must not create"))
    assert actions.send([{"title": "A"}], "m") == {"cards": 0, "events": 0, "errors": []}


def test_send_reports_errors_and_continues(monkeypatch):
    from platform_core import vault_kanban

    def flaky(path, lane, title, body, **_):
        if title == "A":
            raise KeyError("lane")
    monkeypatch.setattr(vault_kanban, "add_card", flaky)
    res = actions.send([{"title": "A"}, {"title": "B"}], "m", board="b.md", lane="x")
    assert res["cards"] == 1 and len(res["errors"]) == 1
