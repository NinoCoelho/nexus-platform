"""Filed meetings: list/search, rename/tags, delete, report redo/undo, and a hostile-input safe bundle."""

import io
import json
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core import host_policy, vault
from platform_core.meeting import store
from platform_core.meeting import report as meeting_report
from platform_core.meeting.transcript import TranscriptFile, new_meeting_id
from platform_core.server.routes import meeting as meeting_route


@pytest.fixture()
def vault_root(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_vault_root", lambda: tmp_path)
    return tmp_path


def _meeting(title="Plano Q4", text="vamos fechar o orçamento") -> str:
    tf = TranscriptFile(new_meeting_id(), title)
    for i in range(6):
        tf.say("me" if i % 2 else "others", f"{text} {i}", i * 10)
    tf.close()
    return tf.meeting_id


def test_ids_of_the_same_minute_do_not_collide(vault_root):
    a, b = _meeting("um"), _meeting("dois")
    assert a != b and b == f"{a}-2"
    assert store.read_meeting(a)["title"] == "um"


def test_list_search_rename_tags_delete(vault_root):
    mid = _meeting("Plano: fase 2")
    other = _meeting("Outra", "assunto diferente")
    assert {m["id"] for m in store.list_meetings()["meetings"]} == {mid, other}
    hits = store.list_meetings("orçamento")["meetings"]
    assert [m["id"] for m in hits] == [mid] and "orçamento" in hits[0]["snippet"]

    got = store.update_meeting(mid, title="Novo: nome", tags=["Vendas", "vendas", "a,b"])
    assert got["title"] == "Novo: nome" and got["tags"] == ["Vendas", "a b"]
    listed = store.list_meetings(tag="vendas")
    assert [m["id"] for m in listed["meetings"]] == [mid] and listed["tags"] == ["a b", "Vendas"]
    assert got["duration_s"] == 50 and "**Você:**" in got["transcript"]

    store.delete_meeting(mid)
    with pytest.raises(store.MeetingNotFound):
        store.read_meeting(mid)


@pytest.mark.parametrize("bad", ["../x", "_profiles", "", "a/b"])
def test_bad_ids_are_not_found(vault_root, bad):
    with pytest.raises(store.MeetingNotFound):
        store.delete_meeting(bad)


def test_report_can_be_redone_and_undone(vault_root):
    mid = _meeting()
    seen = []

    async def complete(system, user, fast, history=None):
        seen.append(system)
        return f"# Relatório {len(seen)}"

    import asyncio

    store.update_meeting(mid, tags=["x"])
    asyncio.run(meeting_report.regenerate(complete, mid))
    asyncio.run(meeting_report.regenerate(complete, mid, "só as decisões"))
    assert "só as decisões" in seen[-1]
    got = store.read_meeting(mid)
    assert "Relatório 2" in got["note"] and got["can_undo_note"] and got["tags"] == ["x"]
    assert "Relatório 1" in store.undo_note(mid)["note"]
    assert "Relatório 2" in store.undo_note(mid)["note"]


def test_bundle_round_trip_never_overwrites(vault_root):
    mid = _meeting()
    vault.write_file(f"meetings/{mid}/artifacts/draft.md", "rascunho")
    copy = store.import_bundle(store.export_bundle(mid))
    assert copy["id"] == f"{mid}-imp" and copy["title"] == "Plano Q4"
    assert [a["label"] for a in copy["artifacts"]] == ["draft"]


def _zip(entries: dict, manifest=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(store.BUNDLE_MANIFEST, json.dumps(manifest or {"format": store.BUNDLE_FORMAT, "id": "../../evil"}))
        for name, content in entries.items():
            z.writestr(name, content)
    return buf.getvalue()


def test_hostile_bundles(vault_root):
    got = store.import_bundle(_zip({
        "transcript.md": "[00:00:01] **Me:** oi", "../escape.md": "x", "/abs.md": "x", "evil.sh": "x",
        ".hidden.md": "x", "artifacts/a/b.md": "x", "context\\..\\y.md": "x",
    }))
    assert got["id"] == "imported-meeting"
    files = sorted(p.relative_to(vault_root).as_posix() for p in vault_root.rglob("*") if p.is_file() and ".git" not in p.parts)
    assert files == ["meetings/imported-meeting/transcript.md"]
    for data in (b"not a zip", _zip({"note.md": "x"}), _zip({"transcript.md": "x"}, {"format": "other/1"}),
                 _zip({"transcript.md": "x"}, {"format": "nexus-meeting-notes/2"})):
        with pytest.raises(store.MeetingError):
            store.import_bundle(data)


def test_routes_are_gated_and_do_not_shadow_the_older_ones(vault_root, monkeypatch):
    app = FastAPI()
    app.include_router(meeting_route.router)
    client = TestClient(app)
    mid = _meeting()
    monkeypatch.setattr(host_policy, "feature_allowed", lambda f: True)
    assert client.get("/meetings").json()["meetings"][0]["id"] == mid
    assert "profiles" in client.get("/meetings/profiles").json()
    assert client.get("/meetings/nope").status_code == 404
    assert client.get(f"/meetings/{mid}/export").headers["content-type"] == "application/zip"
    assert client.patch(f"/meetings/{mid}", json={"title": " "}).status_code == 422
    monkeypatch.setattr(host_policy, "feature_allowed", lambda f: False)
    assert client.get("/meetings").status_code == 403
    assert client.delete(f"/meetings/{mid}").status_code == 403
