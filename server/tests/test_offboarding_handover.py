# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Handover: grants, restricted read through the source worker, import into the recipient's
vault under handover/<name>-<date>/, deletion that keeps the copies."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

from offboarding_fakes import build_world

from nexus_platform_server import offboarding as ob

HIDDEN = {".env", "notes/.env", "config.toml", "docs/passwords.md", "docs/cache.sqlite",
          ".nexus-platform/state.md", "notes/leak.md", "notes/alias.md",
          "_system", "_system/index.md", "Calendars", "Calendars/work.md"}
ALLOWED_SOURCE_CALLS = {("GET", "/vault/tree"), ("GET", "/vault/file"), ("GET", "/vault/raw"),
                        ("GET", "/vault/search"), ("GET", "/sessions")}


def _dest(name: str = "dana") -> str:
    return f"handover/{name}-{dt.datetime.now(dt.UTC).date().isoformat()}"


async def _ready(tmp_path: Path, *, history: bool = False):
    w = await build_world(tmp_path)
    assert (await w.offboard("dana")).status_code == 200
    g = await w.grant("dana", "lee", history=history)
    return w, g


async def test_grant_rules(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    dana = w.ids["dana"]
    url = f"/admin/offboarding/users/{dana}/grants"
    body = {"recipient_user_id": w.ids["lee"], "reason": "transfer"}
    async with w.c("master") as m:
        r = await m.post(url, json=body)  # source still active
        assert r.status_code == 409 and r.json()["code"] == "not_offboarded"
        await w.offboard("dana")
        async with w.c("lee") as lee:
            assert (await lee.post(url, json=body)).status_code == 403  # master only
        assert (await m.post(url, json={**body, "reason": " "})).json()["code"] == "reason_required"
        r = await m.post(url, json={**body, "recipient_user_id": "nope"})
        assert r.status_code == 404
        r = await m.post(url, json={**body, "recipient_user_id": dana})
        assert r.status_code == 409 and r.json()["code"] == "invalid_recipient"
        await m.post(f"/admin/users/{w.ids['eve']}/status", json={"status": "disabled"})
        r = await m.post(url, json={**body, "recipient_user_id": w.ids["eve"]})
        assert r.status_code == 409 and r.json()["code"] == "recipient_inactive"
        r = await m.post(url, json=body)
        assert r.status_code == 200 and r.json()["include_history"] is False
        assert (await m.post(url, json=body)).json()["code"] == "grant_exists"
        # the admin can also be a recipient
        assert (await m.post(url, json={**body, "recipient_user_id": w.ids["master"]})).status_code == 200


async def test_no_grant_is_404_and_grants_are_per_recipient(tmp_path: Path) -> None:
    w, _g = await _ready(tmp_path)
    dana = w.ids["dana"]
    async with w.c("eve") as eve:  # active user without a grant
        assert (await eve.get("/api/handover/grants")).json()["grants"] == []
        for path in (f"/{dana}/tree", f"/{dana}/file?path=notes/a.md", f"/{dana}/search?q=alpha",
                     f"/{dana}/sessions"):
            assert (await eve.get("/api/handover" + path)).status_code == 404, path
        assert (await eve.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})).status_code == 404
    async with w.c("master") as m:  # being master is not enough without a grant
        assert (await m.get(f"/api/handover/{dana}/tree")).status_code == 404
    async with w.c("lee") as lee:
        grants = (await lee.get("/api/handover/grants")).json()["grants"]
        assert [(g["source_email"], g["source_name"]) for g in grants] == [("dana@corp.com", "dana")]
        assert (await lee.get(f"/api/handover/{dana}/tree")).status_code == 200
        assert (await lee.get("/api/handover/not-a-user/tree")).status_code == 404
    async with w.c() as anon:
        assert (await anon.get("/api/handover/grants")).status_code == 401
    # a grant on an ACTIVE account is useless (not offboarded)
    lee_id = w.ids["lee"]
    w.store.create_handover_grant("g-bogus", w.ids["eve"], lee_id, "x", "x", True)
    async with w.c("lee") as lee:
        assert (await lee.get(f"/api/handover/{w.ids['eve']}/tree")).status_code == 404


async def test_tree_never_lists_credentials_hidden_or_symlinks(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    async with w.c("lee") as lee:
        entries = (await lee.get(f"/api/handover/{w.ids['dana']}/tree")).json()["entries"]
    paths = {e["path"] for e in entries}
    assert {"notes", "notes/a.md", "notes/b.md", "notes/sub/c.md", "docs/scan.pdf",
            "docs/report final.png"} <= paths
    assert not (paths & HIDDEN)
    assert not [p for p in paths if "sqlite" in p or p.endswith(".env") or "leak" in p]
    sizes = {e["path"]: e["size"] for e in entries if e["type"] == "file"}
    assert sizes["notes/a.md"] > 0


async def test_file_preview_and_path_attacks(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    base = f"/api/handover/{w.ids['dana']}/file"
    async with w.c("lee") as lee:
        r = await lee.get(base, params={"path": "notes/a.md"})
        assert r.status_code == 200 and "alpha project" in r.json()["content"] and not r.json()["binary"]
        r = (await lee.get(base, params={"path": "docs/scan.pdf"})).json()
        assert r["binary"] and r["content"] == ""
        for p in HIDDEN:  # exists on disk, must be refused (403) — never served
            assert (await lee.get(base, params={"path": p})).status_code == 403, p
        for p in ("../outside/leak.txt", "/etc/passwd", "notes/../../x", "a\\b", "", "~/x", "notes//a.md"):
            assert (await lee.get(base, params={"path": p})).status_code in (400, 422), p
        assert (await lee.get(base, params={"path": "notes/missing.md"})).status_code == 404


async def test_preview_is_size_capped(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    (w.vault("dana") / "notes" / "big.md").write_text("x" * (ob.PREVIEW_BYTES * 3))
    async with w.c("lee") as lee:
        r = (await lee.get(f"/api/handover/{w.ids['dana']}/file", params={"path": "notes/big.md"})).json()
    assert r["truncated"] and len(r["content"]) == ob.PREVIEW_BYTES


async def test_search_filters_and_never_leaks_hidden_hits(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    base = f"/api/handover/{w.ids['dana']}/search"
    async with w.c("lee") as lee:
        # the fake worker's index returns .env/config/passwords/leak too: the gateway drops them
        res = (await lee.get(base, params={"q": "alpha"})).json()
        assert {r["path"] for r in res["results"]} == {"notes/a.md", "notes/b.md"}
        assert {r["path"] for r in (await lee.get(base, params={"q": "alpha", "folder": "notes/sub"})).json()["results"]} == set()
        res = (await lee.get(base, params={"q": "", "type": "pdf,png"})).json()
        assert {r["path"] for r in res["results"]} == {"docs/scan.pdf", "docs/report final.png"}
        res = (await lee.get(base, params={"q": "", "type": "document"})).json()
        assert {r["path"] for r in res["results"]} == {"docs/scan.pdf"}
        res = (await lee.get(base, params={"q": "", "folder": "notes"})).json()
        assert {r["path"] for r in res["results"]} == {"notes/a.md", "notes/b.md", "notes/sub/c.md"}
        future = (dt.datetime.now(dt.UTC) + dt.timedelta(days=2)).date().isoformat()
        assert (await lee.get(base, params={"q": "alpha", "since": future})).json()["count"] == 0
        past = (dt.datetime.now(dt.UTC) - dt.timedelta(days=2)).date().isoformat()
        assert (await lee.get(base, params={"q": "alpha", "since": past})).json()["count"] == 2
        assert (await lee.get(base, params={"q": "alpha", "until": past})).json()["count"] == 0
        assert (await lee.get(base, params={"q": "alpha", "since": "garbage"})).status_code == 422
        assert (await lee.get(base, params={"q": "alpha", "folder": "../x"})).status_code == 400
        assert (await lee.get(base, params={"q": "alpha", "folder": ".nexus-platform"})).status_code == 403


async def test_source_worker_only_sees_allowlisted_get_routes(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path, history=True)
    w.worker("dana").sessions = {"s1": "# chat\n"}
    dana = w.ids["dana"]
    async with w.c("lee") as lee:
        await lee.get(f"/api/handover/{dana}/tree")
        await lee.get(f"/api/handover/{dana}/file", params={"path": "notes/a.md"})
        await lee.get(f"/api/handover/{dana}/search", params={"q": "alpha"})
        await lee.get(f"/api/handover/{dana}/sessions")
        await lee.post(f"/api/handover/{dana}/import", json={"folders": ["notes"], "sessions": ["s1"]})
    seen = set(w.worker("dana").requests)
    assert seen and all(m == "GET" for m, _ in seen)
    assert all(p in {x for _, x in ALLOWED_SOURCE_CALLS} or p.endswith("/export") for _, p in seen), seen
    assert not w.worker("dana").writes  # nothing is ever written to the source
    # the source worker is only ever requested with the internal flag
    assert {flag for uid, flag in w.sup.ensure_calls if uid == dana} == {True}
    # and no worker of a third party was touched by handover reads
    assert w.worker("eve").requests == [] and w.worker("master").requests == []


async def test_import_writes_only_under_handover_and_never_overwrites(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    dana, lee_v = w.ids["dana"], w.vault("lee")
    (lee_v / "mine.md").write_text("mine")
    dest = _dest()
    async with w.c("lee") as lee:
        r = await lee.post(f"/api/handover/{dana}/import", json={
            "files": ["notes/a.md", "docs/scan.pdf", "docs/report final.png",
                      ".env", "docs/passwords.md", "notes/leak.md", "../x", "nope.md"],
            "folders": ["notes/sub", ".nexus-platform"],
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["dest_dir"] == dest
        dests = {i["src"]: i["dest"] for i in body["imported"]}
        assert dests == {
            "notes/a.md": f"{dest}/notes/a.md", "docs/scan.pdf": f"{dest}/docs/scan.pdf",
            "docs/report final.png": f"{dest}/docs/report_final.png",  # /vault/upload renames
            "notes/sub/c.md": f"{dest}/notes/sub/c.md",
        }
        skipped = {s["path"] for s in body["skipped"]}
        assert {".env", "docs/passwords.md", "notes/leak.md", "nope.md", ".nexus-platform"} <= skipped
        assert body["bytes"] == sum(i["bytes"] for i in body["imported"])
        # every write to the recipient is under handover/<name>-<date>/
        assert w.worker("lee").writes and all(p.startswith(dest + "/") for p in w.worker("lee").writes)
        assert (lee_v / dest / "notes" / "a.md").read_text().startswith("# A")
        assert (lee_v / dest / "docs" / "scan.pdf").read_bytes().startswith(b"%PDF")
        assert (lee_v / "mine.md").read_text() == "mine"
        assert not (lee_v / dest / ".env").exists()
        # second batch the same day: nothing is overwritten, suffixes are added
        (w.vault("dana") / "notes" / "a.md").write_text("# A v2\n")
        r2 = (await lee.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})).json()
        assert r2["imported"][0]["dest"] == f"{dest}/notes/a-2.md"
        r3 = (await lee.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})).json()
        assert r3["imported"][0]["dest"] == f"{dest}/notes/a-3.md"
        assert (lee_v / dest / "notes" / "a.md").read_text().startswith("# A\n")  # original copy intact
        assert (lee_v / dest / "notes" / "a-2.md").read_text() == "# A v2\n"
    # source untouched
    assert (w.vault("dana") / "notes" / "a.md").read_text() == "# A v2\n"


async def test_import_folder_dry_run_and_caps(tmp_path: Path, monkeypatch) -> None:
    w, _ = await _ready(tmp_path)
    dana = w.ids["dana"]
    async with w.c("lee") as lee:
        pre = (await lee.post(f"/api/handover/{dana}/import", json={"folders": ["notes"], "dry_run": True})).json()
        assert pre["dry_run"] and pre["files"] == 3 and pre["bytes"] > 0  # a, b, sub/c (no leak/alias/.env)
        assert w.worker("lee").writes == []
        monkeypatch.setattr(ob, "MAX_IMPORT_FILES", 2)
        r = await lee.post(f"/api/handover/{dana}/import", json={"folders": ["notes"]})
        assert r.status_code == 413 and r.json()["code"] == "import_too_large"
        assert r.json()["params"]["files"] == 3
        assert w.worker("lee").writes == []
        monkeypatch.setattr(ob, "MAX_IMPORT_FILES", 300)
        monkeypatch.setattr(ob, "MAX_IMPORT_BYTES", 10)
        assert (await lee.post(f"/api/handover/{dana}/import", json={"folders": ["notes"]})).status_code == 413


async def test_history_only_with_include_history_and_is_redacted(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path, history=False)
    dana = w.ids["dana"]
    secret = "sk-abcdefghijklmnopqrstuvwxyz123456"
    w.worker("dana").sessions = {"s1": f"# chat\n\nuse key {secret} and Bearer abcdefghijklmnop1234\n"}
    async with w.c("lee") as lee:
        assert (await lee.get(f"/api/handover/{dana}/sessions")).json()["code"] == "history_not_granted"
        r = await lee.post(f"/api/handover/{dana}/import", json={"sessions": ["s1"]})
        assert r.status_code == 403
    assert w.worker("dana").requests == [] or all(p != "/sessions/s1/export" for _, p in w.worker("dana").requests)
    # a second recipient WITH history
    async with w.c("master") as m:
        r = await m.post(f"/admin/offboarding/users/{dana}/grants", json={
            "recipient_user_id": w.ids["eve"], "reason": "legal", "include_history": True})
        assert r.status_code == 200
    async with w.c("eve") as eve:
        sess = (await eve.get(f"/api/handover/{dana}/sessions")).json()["sessions"]
        assert [s["id"] for s in sess] == ["s1"]
        r = (await eve.post(f"/api/handover/{dana}/import", json={"sessions": ["s1", "../x", ]}))
        assert r.status_code == 400  # bad session id rejected before anything runs
        r = (await eve.post(f"/api/handover/{dana}/import", json={"sessions": ["s1"]})).json()
    out = w.vault("eve") / r["imported"][0]["dest"]
    assert r["imported"][0]["dest"] == f"{_dest()}/sessions/s1.md"
    text = out.read_text()
    assert secret not in text and "abcdefghijklmnop1234" not in text and "[REDACTED]" in text


async def test_revoke_blocks_further_access(tmp_path: Path) -> None:
    w, g = await _ready(tmp_path)
    dana = w.ids["dana"]
    async with w.c("lee") as lee:
        assert (await lee.get(f"/api/handover/{dana}/tree")).status_code == 200
        async with w.c("master") as m:
            assert (await m.delete(f"/admin/offboarding/grants/{g['id']}")).json()["revoked_at"]
            assert (await m.post(f"/admin/offboarding/grants/{g['id']}/revoke")).status_code == 200  # idempotent
            assert (await m.delete("/admin/offboarding/grants/nope")).status_code == 404
        assert (await lee.get(f"/api/handover/{dana}/tree")).status_code == 404
        assert (await lee.get("/api/handover/grants")).json()["grants"] == []
        assert (await lee.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})).status_code == 404
    acts = [a["action"] for a in w.store.list_offboard_audit(limit=50)]
    assert acts.count("handover_revoke") == 1  # the idempotent repeat is not re-audited
    # copies already made stay (nothing to revoke there)
    async with w.c("master") as m:  # and a fresh grant works again
        assert (await m.post(f"/admin/offboarding/users/{dana}/grants", json={
            "recipient_user_id": w.ids["lee"], "reason": "again"})).status_code == 200


async def test_delete_keeps_copies_and_blocks_further_handover(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    dana, lee_v = w.ids["dana"], w.vault("lee")
    dana_home = Path(w.store.get_user(dana)["home_path"])
    url = f"/admin/offboarding/users/{dana}"
    async with w.c("lee") as lee:
        r = (await lee.post(f"/api/handover/{dana}/import", json={"folders": ["notes"]})).json()
        assert r["count"] == 3
    assert dana_home.exists()
    async with w.c("master") as m:
        async def delete(body: dict, method: str = "DELETE"):
            return await m.request(method, url, json=body)

        for bad in ({}, {"confirm_email": "wrong@corp.com"}, {"confirm_email": ""}):
            r = await delete(bad)
            assert r.status_code == 422 and r.json()["code"] == "confirm_email_mismatch", r.text
        async with w.c("lee") as lee:
            assert (await lee.request("DELETE", url, json={"confirm_email": "dana@corp.com"})).status_code == 403
        assert dana_home.exists() and w.store.get_user(dana)
        # only offboarded accounts can be deleted
        eve_url = f"/admin/offboarding/users/{w.ids['eve']}"
        r = await m.request("DELETE", eve_url, json={"confirm_email": "eve@corp.com"})
        assert r.status_code == 409 and r.json()["code"] == "delete_requires_offboarded"
        r = await delete({"confirm_email": "DANA@corp.com"})
        assert r.status_code == 200 and r.json() == {"id": dana, "deleted": True, "grants_removed": 1}
        assert (await delete({"confirm_email": "dana@corp.com"})).status_code == 404
    assert w.store.get_user(dana) is None and not dana_home.exists()
    assert w.store.list_handover_grants(source_user_id=dana) == []
    dest = _dest()
    assert (lee_v / dest / "notes" / "a.md").exists() and (lee_v / dest / "notes" / "sub" / "c.md").exists()
    async with w.c("lee") as lee:
        assert (await lee.get("/api/handover/grants")).json()["grants"] == []
        assert (await lee.get(f"/api/handover/{dana}/tree")).status_code == 404
        assert (await lee.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})).status_code == 404
        # copies stay reachable through the recipient's own (normal) vault routes
    assert os.path.isfile(lee_v / dest / "notes" / "b.md")
    actions = [a["action"] for a in w.store.list_offboard_audit(limit=100, user_id=dana)]
    assert actions[0] == "user_delete" and "handover_import" in actions


async def test_everything_is_audited(tmp_path: Path) -> None:
    w, g = await _ready(tmp_path)
    dana = w.ids["dana"]
    async with w.c("lee") as lee:
        await lee.get(f"/api/handover/{dana}/tree")
        await lee.get(f"/api/handover/{dana}/file", params={"path": "notes/a.md"})
        await lee.get(f"/api/handover/{dana}/search", params={"q": "alpha"})
        await lee.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})
    async with w.c("master") as m:
        await m.delete(f"/admin/offboarding/grants/{g['id']}")
        await m.request("DELETE", f"/admin/offboarding/users/{dana}", json={"confirm_email": "dana@corp.com"})
        items = (await m.get("/admin/offboarding/audit?limit=100")).json()["items"]
    acts = [i["action"] for i in reversed(items)]
    assert acts == ["offboard", "handover_grant", "handover_browse", "handover_browse", "handover_browse",
                    "handover_import", "handover_revoke", "user_delete_started", "user_delete"]
    imp = next(i for i in items if i["action"] == "handover_import")
    assert imp["actor"] == w.ids["lee"] and imp["recipient"] == w.ids["lee"] and imp["target_user"] == dana
    import json as _json

    detail = _json.loads(imp["detail_json"])
    assert detail["imported"][0]["src"] == "notes/a.md" and detail["bytes"] > 0
    assert all(i["op_id"] for i in items)
    grant = next(i for i in items if i["action"] == "handover_grant")
    assert grant["reason"] == "knowledge transfer" and _json.loads(grant["detail_json"])["include_history"] is False


async def test_audit_filter_and_pagination(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    dana = w.ids["dana"]
    async with w.c("lee") as lee:
        for _ in range(3):
            await lee.get(f"/api/handover/{dana}/tree")
        await lee.post(f"/api/handover/{dana}/import", json={"files": ["notes/a.md"]})
    async with w.c("master") as m:
        base = "/admin/offboarding/audit"
        only = (await m.get(f"{base}?action=handover_import")).json()["items"]
        assert [i["action"] for i in only] == ["handover_import"]
        multi = (await m.get(f"{base}?action=offboard, handover_grant")).json()["items"]
        assert {i["action"] for i in multi} == {"offboard", "handover_grant"}
        allrows = (await m.get(f"{base}?limit=100")).json()["items"]
        assert len(allrows) == 6  # offboard, grant, 3 browse, import
        p1 = (await m.get(f"{base}?limit=3")).json()["items"]
        p2 = (await m.get(f"{base}?limit=3&before_id={p1[-1]['id']}")).json()["items"]
        p3 = (await m.get(f"{base}?limit=3&offset=3")).json()["items"]
        assert [i["id"] for i in p2] == [i["id"] for i in p3]
        assert [i["id"] for i in p1 + p2] == [i["id"] for i in allrows[:6]]
        nobrowse = (await m.get(
            f"{base}?action=offboard,handover_grant,handover_import,handover_revoke,user_delete")).json()["items"]
        assert all(i["action"] != "handover_browse" for i in nobrowse) and len(nobrowse) == 3


async def test_dry_run_counts_session_bytes_like_the_real_import(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path, history=True)
    dana = w.ids["dana"]
    w.worker("dana").sessions = {"s1": "# chat\n\nhello world\n"}
    async with w.c("lee") as lee:
        files_only = (await lee.post(f"/api/handover/{dana}/import",
                                     json={"files": ["notes/a.md"], "dry_run": True})).json()
        pre = (await lee.post(f"/api/handover/{dana}/import",
                              json={"files": ["notes/a.md"], "sessions": ["s1", "nope"], "dry_run": True})).json()
        real = (await lee.post(f"/api/handover/{dana}/import",
                               json={"files": ["notes/a.md"], "sessions": ["s1", "nope"]})).json()
    assert pre["sessions"] == 1 and pre["bytes"] > files_only["bytes"]
    assert any(s["path"] == "session:nope" for s in pre["skipped"])
    assert pre["bytes"] == real["bytes"]


async def test_scaffolding_dirs_are_hidden_everywhere(tmp_path: Path) -> None:
    w, _ = await _ready(tmp_path)
    dana = w.ids["dana"]
    async with w.c("lee") as lee:
        paths = {e["path"] for e in (await lee.get(f"/api/handover/{dana}/tree")).json()["entries"]}
        assert not [p for p in paths if p.lower().startswith(("_system", "calendars"))]
        res = (await lee.get(f"/api/handover/{dana}/search", params={"q": "", "folder": "notes"})).json()
        assert res["count"] == 3
        res = (await lee.get(f"/api/handover/{dana}/search", params={"q": "alpha"})).json()
        assert {r["path"] for r in res["results"]} == {"notes/a.md", "notes/b.md"}
        assert (await lee.get(f"/api/handover/{dana}/file", params={"path": "_system/index.md"})).status_code == 403
        assert (await lee.get(f"/api/handover/{dana}/search", params={"q": "", "folder": "Calendars"})).status_code == 403
        r = (await lee.post(f"/api/handover/{dana}/import",
                            json={"folders": ["_system", "Calendars"], "files": ["Calendars/work.md"],
                                  "dry_run": True})).json()
        assert r["files"] == 0 and len(r["skipped"]) == 3
    assert ob.blocked_reason("_system/x.md") and ob.blocked_reason("Calendars/a/b.md")
    assert ob.blocked_reason("notes/_system/x.md") is None  # only the vault root scaffolding


async def test_session_sizes_count_towards_the_import_caps(tmp_path: Path, monkeypatch) -> None:
    w, _ = await _ready(tmp_path, history=True)
    dana = w.ids["dana"]
    w.worker("dana").sessions = {"s1": "x" * 5000, "s2": "y" * 5000}
    url = f"/api/handover/{dana}/import"
    async with w.c("lee") as lee:
        files = (await lee.post(url, json={"files": ["notes/a.md"], "dry_run": True})).json()["bytes"]
        both = {"files": ["notes/a.md"], "sessions": ["s1", "s2"]}
        total = (await lee.post(url, json={**both, "dry_run": True})).json()["bytes"]
        assert total >= files + 10000
        # files alone fit, files + sessions do not: byte cap (dry_run and real import agree)
        monkeypatch.setattr(ob, "MAX_IMPORT_BYTES", total - 1)
        assert (await lee.post(url, json={"files": ["notes/a.md"], "dry_run": True})).status_code == 200
        for dry in (True, False):
            r = await lee.post(url, json={**both, "dry_run": dry})
            assert r.status_code == 413 and r.json()["code"] == "import_too_large", r.text
            assert r.json()["params"]["bytes"] == total
        assert w.worker("lee").writes == []
        # file-count cap: 1 file + 2 sessions = 3 > 2
        monkeypatch.setattr(ob, "MAX_IMPORT_BYTES", 64 * 1024 * 1024)
        monkeypatch.setattr(ob, "MAX_IMPORT_FILES", 2)
        for dry in (True, False):
            r = await lee.post(url, json={**both, "dry_run": dry})
            assert r.status_code == 413 and r.json()["params"]["files"] == 3
        assert w.worker("lee").writes == []
        monkeypatch.setattr(ob, "MAX_IMPORT_FILES", 3)
        real = (await lee.post(url, json=both)).json()
        assert real["count"] == 3 and real["bytes"] == total


async def test_delete_failure_keeps_account_and_audits_failure(tmp_path: Path, monkeypatch) -> None:
    import shutil

    w, _ = await _ready(tmp_path)
    dana = w.ids["dana"]
    home = Path(w.store.get_user(dana)["home_path"])
    url = f"/admin/offboarding/users/{dana}"
    real_rmtree = shutil.rmtree

    def boom(*_a, **_k):
        raise PermissionError("secret-path-detail")

    async with w.c("master") as m:
        monkeypatch.setattr(ob.shutil, "rmtree", boom)
        r = await m.request("DELETE", url, json={"confirm_email": "dana@corp.com"})
        assert r.status_code == 500 and r.json()["code"] == "home_delete_failed"
        assert w.store.get_user(dana)["status"] == "offboarded" and home.exists()
        rows = w.store.list_offboard_audit(limit=100, user_id=dana)
        actions = [a["action"] for a in rows]
        assert actions[:2] == ["user_delete_failed", "user_delete_started"] and "user_delete" not in actions
        failed = rows[0]
        assert failed["op_id"] == rows[1]["op_id"] and "PermissionError" in failed["detail_json"]
        assert "secret-path-detail" not in failed["detail_json"]
        # re-deletable once the problem is gone
        monkeypatch.setattr(ob.shutil, "rmtree", real_rmtree)
        r = await m.request("DELETE", url, json={"confirm_email": "dana@corp.com"})
        assert r.status_code == 200, r.text
    assert w.store.get_user(dana) is None and not home.exists()
    actions = [a["action"] for a in w.store.list_offboard_audit(limit=100, user_id=dana)]
    assert actions[:3] == ["user_delete", "user_delete_started", "user_delete_failed"]
