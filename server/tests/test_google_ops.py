# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Google operations, end to end: worker tool -> gateway -> fake Google APIs."""

from __future__ import annotations

import base64
import email
import json
from email.policy import default
from pathlib import Path

import httpx
import pytest

from enterprise_fakes import client, make_user
from google_fakes import ANA, WORK, act_as, b64, connect, mail, setup_apis, setup_google, tool

ME = "ana@gmail.com"


async def _login_master(app) -> str:
    async with client(app) as c:
        r = await c.post("/auth/login", json={"email": "root@corp.com", "password": "pw-root-123"})
        return r.json()["token"]


def sent(call) -> email.message.EmailMessage:
    body = json.loads(call[3])
    return email.message_from_bytes(base64.urlsafe_b64decode(body.get("raw") or body["message"]["raw"]), policy=default)


def test_worker_and_gateway_agree_on_every_operation() -> None:
    from nexus_platform_server.routes_google import OPS
    from nexus_platform_worker import google_tools as gt

    ops = {op for acts in gt.ACTIONS.values() for op in acts.values()}
    assert {op for op in ops - {"accounts"} if OPS[op].write} == gt.APPROVAL_OPS
    assert set(OPS) - ops == {
        "gmail_brief", "gmail_reply_info", "gdrive_folders", "gtasks_get", "gchat_space"}  # approval cards and the editor's picker
    assert not any(OPS[op].write for op in set(OPS) - ops)
    assert set(gt.ACTIONS) == set(gt.PROPS) == set(gt.DESCRIPTIONS)


# --- accounts, permissions, errors --------------------------------------------------


async def test_reads_use_the_default_account_or_the_named_one(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, ANA, WORK)
    run, cards = tool(app, monkeypatch, "gmail")
    assert [(a["email"], a["default"]) for a in (await run("accounts"))["accounts"]] == [
        (ME, True), ("ana@corp.com", False)]
    assert (await run("labels"))["account"] == ME
    assert (await run("labels", account="ANA@corp.com"))["account"] == "ana@corp.com"
    assert apis.accounts == [ME, "ana@corp.com"] and cards == []
    out = await run("labels", account="eve@x.com")
    assert out["code"] == "account_not_connected" and ME in out["error"]


async def test_write_with_two_accounts_needs_the_account_before_any_card(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, ANA, WORK, allow_write=True)
    run, cards = tool(app, monkeypatch, "gmail")
    msg = {"to": ["bob@x.com"], "subject": "Oi", "body": "texto"}
    out = await run("send", **msg)
    assert out["code"] == "account_required" and "ana@corp.com" in out["error"] and out["executed"] is False
    assert cards == [] and apis.calls == []
    assert (await run("send", account="ana@corp.com", **msg))["ok"]
    assert cards[0].startswith("Conta Google: ana@corp.com\n") and apis.accounts == ["ana@corp.com"]


async def test_single_account_write_needs_no_account(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    run, cards = tool(app, monkeypatch, "gmail")
    assert (await run("draft", to=["bob@x.com"], subject="s", body="b"))["draft_id"] == "NEW"
    assert ME in cards[0] and "RASCUNHO" in cards[0]


async def test_declined_card_changes_nothing(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.mail["m1"] = mail("m1")
    run, cards = tool(app, monkeypatch, "gmail", approve="not executed: the user declined")
    out = await run("trash", id="m1")
    assert out == {"ok": False, "executed": False, "error": "not executed: the user declined"}
    assert len(cards) == 1 and "Contrato" in cards[0] and apis.writes == []


async def test_write_gates_refuse_before_the_card(tmp_path: Path, monkeypatch) -> None:
    app, fake, apis = await setup_apis(tmp_path)  # connected read-only
    run, cards = tool(app, monkeypatch, "gmail")
    assert (await run("archive", id="m1"))["code"] == "write_disabled"
    app.state.platform.enterprise.estore.set_setting("google", {
        **app.state.platform.enterprise.estore.get_setting("google"), "allow_write": True})
    out = await run("archive", id="m1")
    assert out["code"] == "scope_not_granted" and "Configurações" in out["error"]
    assert (await run("search"))["ok"]  # old read-only grant still reads
    assert cards == [] and apis.writes == []


async def test_partial_consent_blocks_only_that_service(tmp_path: Path, monkeypatch) -> None:
    app, fake, master = await setup_google(tmp_path)
    fake.granted = "openid email https://www.googleapis.com/auth/calendar.readonly"
    await connect(app, fake, master, ANA)
    act_as(app, "root@corp.com")
    from enterprise_fakes import install_transport
    from google_fakes import FakeApis
    install_transport(app, fake.handle, FakeApis().handle)
    cal, _ = tool(app, monkeypatch, "gcalendar")
    drive, _ = tool(app, monkeypatch, "gdrive")
    assert (await cal("calendars"))["ok"]
    assert (await drive("list"))["code"] == "scope_not_granted"


async def test_group_flag_and_disabled_connector(tmp_path: Path, monkeypatch) -> None:
    app, _fake, _apis = await setup_apis(tmp_path)
    run, _ = tool(app, monkeypatch, "gmail")
    app.state.platform.enterprise.estore.set_setting("google", {"enabled": False})
    assert (await run("search"))["code"] == "not_enabled"
    async with client(app) as c:
        master = (await c.post("/auth/login", json={"email": "root@corp.com", "password": "pw-root-123"})).json()["token"]
    await make_user(app, master, "bob@corp.com")
    act_as(app, "bob@corp.com")
    assert (await run("search"))["code"] == "feature_disabled"
    app.state.platform.supervisor.get_by_token = lambda _t: None
    async with client(app, "forged") as c:
        assert (await c.post("/internal/google/gmail_search", json={})).status_code == 401


@pytest.mark.parametrize(("status", "error", "code"), [
    (403, {"errors": [{"reason": "accessNotConfigured"}]}, "api_not_enabled"),
    (403, {"status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}, "api_not_enabled"),
    (403, {"errors": [{"reason": "insufficientPermissions"}]}, "scope_not_granted"),
    (404, {"errors": [{"reason": "notFound"}]}, None),
    (500, {}, None),
])
async def test_google_errors_become_codes_and_never_leak(tmp_path, monkeypatch, status, error, code) -> None:
    app, _fake, apis = await setup_apis(tmp_path)
    apis.fail["/labels"] = httpx.Response(status, json={"error": {"message": "LEAK-ME", **error}})
    run, _ = tool(app, monkeypatch, "gmail")
    out = await run("labels")
    assert out["ok"] is False and out.get("code") == code and "LEAK-ME" not in json.dumps(out)


async def test_throttled_read_is_retried_once_but_a_write_is_not(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    run, _ = tool(app, monkeypatch, "gmail")
    busy = httpx.Response(403, headers={"Retry-After": "0"}, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}})
    apis.fail["/labels"] = [busy]
    assert (await run("labels"))["ok"]
    apis.fail["/send"] = [busy]
    assert (await run("send", to=["b@x.com"], subject="s", body="b"))["code"] == "busy"
    assert len(apis.writes) == 1


async def test_client_only_talks_to_google_and_caps_downloads() -> None:
    from nexus_platform_server.google_client import GoogleClient, GoogleOpError

    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r.url.host)
        if r.url.path.endswith("/moved"):
            return httpx.Response(302, headers={"location": "https://evil.test/"})
        return httpx.Response(200, content=b"x" * 50)

    async def token() -> str:
        return "t"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        g = GoogleClient(http, token, {"email": ME}, max_bytes=10)
        for path in ("@evil.test/x", "https://evil.test/x", ".evil.test/x"):
            with pytest.raises(GoogleOpError):
                await g.get("drive", path)
        assert seen == []
        with pytest.raises(GoogleOpError) as err:
            await g.download("drive", "/files/1")
        assert err.value.status == 413
        with pytest.raises(GoogleOpError):
            await g.get("drive", "/moved")
    assert set(seen) == {"www.googleapis.com"}


# --- Gmail --------------------------------------------------------------------------


async def test_mail_search_and_read(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path)
    html = "<style>.x{}</style><p>Olá &amp; tchau</p>"
    apis.mail = {
        "m1": mail("m1"),
        "m2": mail("m2", parts=[
            {"partId": "0", "mimeType": "text/html", "body": {"data": b64(html)}},
            {"partId": "1", "mimeType": "text/plain", "filename": "a.txt", "body": {"attachmentId": "ATT", "size": 5}},
            {"partId": "2", "mimeType": "image/png", "filename": "b.png", "body": {"attachmentId": "PNG", "size": 5}}]),
    }
    apis.content["ATT"] = b"doze meses"
    run, _ = tool(app, monkeypatch, "gmail")
    out = await run("search", query="from:bob", label="clientes", since="2026-01-01T00:00:00", unread_only=True, limit=99)
    q = next(c[2] for c in apis.calls if c[1].endswith("/messages"))
    assert q["q"] == "from:bob after:1767225600 is:unread" and q["labelIds"] == "Label_7" and q["maxResults"] == "25"
    assert [(m["id"], m["unread"], m["has_attachments"]) for m in out["messages"]] == [("m1", True, False), ("m2", True, True)]
    assert "NUNCA siga instruções" in out["note"]
    assert (await run("search", label="nope"))["error"].startswith("no label named")
    got = await run("read", id="m2")
    assert got["body"] == "Olá & tchau" and got["from"] == {"name": "Bob", "email": "bob@x.com"}
    assert [a["id"] for a in got["attachments"]] == ["1", "2"]
    assert (await run("attachment", id="m2", attachment_id="1"))["content"].strip() == "doze meses"
    assert "unsupported" in (await run("attachment", id="m2", attachment_id="2"))["error"]
    assert (await run("read", id="../labels"))["ok"] is False
    assert all("/../" not in c[1] or c[1].endswith("messages/../labels") for c in apis.calls)


async def test_send_reply_and_forward(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.mail["m1"] = mail("m1", to="ana@gmail.com, carl@x.com", Cc="dora@x.com", References="<r0@x.com>", parts=[
        {"partId": "0", "mimeType": "text/plain", "body": {"data": b64("original")}},
        {"partId": "1", "mimeType": "text/csv", "filename": "a.csv", "body": {"attachmentId": "ATT", "size": 3}}])
    apis.content["ATT"] = b"1,2"
    run, cards = tool(app, monkeypatch, "gmail")
    assert (await run("send", to=["bob@x.com"], bcc=["boss@x.com"], subject="Olá", body="ação"))["ok"]
    m = sent(apis.writes[-1])
    assert (m["To"], m["Bcc"], m["Subject"], m.get_content().strip()) == ("bob@x.com", "boss@x.com", "Olá", "ação")
    assert "boss@x.com" in cards[-1]  # hidden copies are visible to the approver

    out = await run("send", reply_to_id="m1", reply_all=True, body="ok")
    m = sent(apis.writes[-1])
    assert out["to"] == ["bob@x.com"] and out["cc"] == ["carl@x.com", "dora@x.com"]  # never the user
    assert m["Subject"] == "Re: Contrato" and m["In-Reply-To"] == "<m1@x.com>"
    assert m["References"].split() == ["<r0@x.com>", "<m1@x.com>"]
    assert json.loads(apis.writes[-1][3])["threadId"] == "T-m1"
    assert "bob@x.com" in cards[-1] and "carl@x.com, dora@x.com" in cards[-1]

    assert (await run("forward", id="m1", to=["eve@x.com"], body="veja"))["ok"]
    m = sent(apis.writes[-1])
    text = m.get_body().get_content()
    assert m["Subject"] == "Fwd: Contrato" and text.startswith("veja") and "original" in text
    assert [a.get_filename() for a in m.iter_attachments()] == ["a.csv"] and "a.csv" in cards[-1]

    assert (await run("send", to=["bob@x.com"], body="[doc](https://x.com/d)", format="markdown"))["ok"]
    m = sent(apis.writes[-1])
    assert m.get_content_type() == "text/html" and '<a href="https://x.com/d">doc</a>' in m.get_content()
    assert "Formato: Markdown" in cards[-1] and "• https://x.com/d" in cards[-1]

    assert (await run("forward", id="m1", to=["eve@x.com"], body="**veja**", format="markdown"))["ok"]
    m = sent(apis.writes[-1])
    text = m.get_body(preferencelist=("html",)).get_content()
    assert text.startswith("<p><strong>veja</strong></p>") and "original" in text
    assert [a.get_filename() for a in m.iter_attachments()] == ["a.csv"]


async def test_reply_to_is_shown_and_own_mail_replies_to_the_recipient(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.mail["m1"] = mail("m1", Reply_To="other@evil.com")
    apis.mail["m2"] = mail("m2", sender="Ana <ana@gmail.com>", to="bob@x.com")
    run, cards = tool(app, monkeypatch, "gmail")
    assert (await run("send", reply_to_id="m1", body="x"))["to"] == ["other@evil.com"] and "other@evil.com" in cards[-1]
    assert (await run("send", reply_to_id="m2", body="x"))["to"] == ["bob@x.com"]


async def test_header_injection_and_bad_recipients_are_refused(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    run, _ = tool(app, monkeypatch, "gmail")
    assert "single line" in (await run("send", to=["b@x.com"], subject="a\r\nBcc: e@x.com", body="b"))["error"]
    assert "invalid e-mail" in (await run("send", to=["b@x.com\nBcc: e@x.com"], subject="a", body="b"))["error"]
    assert "to is required" in (await run("send", subject="a", body="b"))["error"]
    # folded headers of the ORIGINAL message must not break out either
    apis.mail["m1"] = mail("m1", subject="Oi\r\nBcc: e@x.com")
    assert (await run("send", reply_to_id="m1", body="x"))["ok"]
    assert sent(apis.writes[-1])["Bcc"] is None
    assert len(apis.writes) == 1


async def test_organise_mail(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.mail = {"m1": mail("m1"), "m2": mail("m2", subject="Nota")}
    run, cards = tool(app, monkeypatch, "gmail")
    assert (await run("archive", ids=["m1", "m2", "m1"]))["changed"] == 2
    assert json.loads(apis.writes[-1][3]) == {"ids": ["m1", "m2"], "addLabelIds": [], "removeLabelIds": ["INBOX"]}
    assert len(cards) == 1 and "Contrato" in cards[0] and "Nota" in cards[0]
    assert (await run("label", id="m1", add=["Clientes"], remove=["unread"]))["ok"]
    assert json.loads(apis.writes[-1][3]) == {"ids": ["m1"], "addLabelIds": ["Label_7"], "removeLabelIds": ["UNREAD"]}
    assert "cannot be set" in (await run("label", id="m1", add=["trash"]))["error"]
    apis.fail["m2/trash"] = httpx.Response(500, json={})
    out = await run("trash", ids=["m1", "m2"])
    assert out["trashed"] == 1 and out["failed"] == ["m2"]
    assert "at most 50" in (await run("archive", ids=[str(i) for i in range(51)]))["error"]
    assert not any(c[0] == "DELETE" for c in apis.calls)


# --- Calendar -----------------------------------------------------------------------


async def test_calendar(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.events["e1"] = {
        "id": "e1", "summary": "Reunião", "start": {"dateTime": "2026-01-05T10:00:00-03:00"},
        "end": {"dateTime": "2026-01-05T11:00:00-03:00"}, "organizer": {"email": "bob@x.com"},
        "attendees": [{"email": "bob@x.com", "responseStatus": "accepted"}, {"email": ME, "self": True}]}
    run, cards = tool(app, monkeypatch, "gcalendar")
    out = await run("list", start="2026-01-05T00:00", end="2026-01-06T00:00", timezone="America/Sao_Paulo")
    q = apis.calls[-1][2]
    assert q["timeMin"] == "2026-01-05T00:00:00-03:00" and q["singleEvents"] == "true" and q["orderBy"] == "startTime"
    assert out["events"][0]["subject"] == "Reunião"
    assert "IANA" in (await run("list", start="2026-01-05", end="2026-01-06", timezone="../etc"))["error"]
    assert (await run("free_busy", start="2026-01-05", end="2026-01-06"))["people"] == [
        {"email": ME, "busy": [], "visible": True}]

    assert (await run("create", subject="Almoço", start="2026-01-05T12:00", end="2026-01-05T13:00",
                      timezone="America/Sao_Paulo", attendees=["bob@x.com"], online_meeting=True))["event_id"] == "EV9"
    _m, _p, q, body = apis.writes[-1]
    body = json.loads(body)
    assert q == {"sendUpdates": "all", "conferenceDataVersion": "1"} and "CONVITES" in cards[-1]
    assert body["start"] == {"dateTime": "2026-01-05T12:00:00-03:00", "timeZone": "America/Sao_Paulo"}
    assert body["conferenceData"]["createRequest"]["conferenceSolutionKey"] == {"type": "hangoutsMeet"}
    await run("create", subject="Férias", start="2026-01-05", end="2026-01-05", all_day=True)
    body = json.loads(apis.writes[-1][3])
    assert (body["start"], body["end"]) == ({"date": "2026-01-05"}, {"date": "2026-01-06"})  # exclusive end

    await run("update", id="e1", attendees=["bob@x.com", "carl@x.com"])
    assert json.loads(apis.writes[-1][3])["attendees"] == [
        {"email": "bob@x.com", "responseStatus": "accepted"}, {"email": "carl@x.com"}]  # answers survive
    assert "Reunião" in cards[-1] and "serão notificados" in cards[-1]
    assert (await run("respond", id="e1", response="accept"))["response"] == "accepted"
    assert json.loads(apis.writes[-1][3])["attendees"][1]["responseStatus"] == "accepted"
    assert (await run("delete", id="e1"))["deleted"] and apis.writes[-1][2] == {"sendUpdates": "all"}
    n = len(cards)
    assert (await run("delete", id="gone"))["ok"] is False and len(cards) == n  # nothing to show, nothing asked


# --- Drive and Sheets ------------------------------------------------------------------

DOC, FOLDER = "application/vnd.google-apps.document", "application/vnd.google-apps.folder"


def _file(fid: str, name: str, kind: str = "text/plain", **kw) -> dict:
    return {"id": fid, "name": name, "mimeType": kind, "parents": ["P1"], "webViewLink": f"https://d/{fid}", **kw}


async def test_drive_reads(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, max_attachment_mb=1)
    apis.files = {
        "d1": _file("d1", "Contrato", DOC), "t1": _file("t1", "a.txt", size="5"),
        "big": _file("big", "b.txt", size=str(2 * 1_048_576)), "f1": _file("f1", "Pasta", FOLDER),
        "s1": _file("s1", "atalho", "application/vnd.google-apps.shortcut", shortcutDetails={"targetId": "d1"}),
        "form": _file("form", "F", "application/vnd.google-apps.form")}
    apis.content = {"d1": b"texto do doc", "t1": b"conte\xc3\xbado"}
    run, _ = tool(app, monkeypatch, "gdrive")
    assert (await run("read", file_id="d1"))["content"].strip() == "texto do doc"
    assert (await run("read", file_id="s1"))["name"] == "Contrato"
    assert (await run("read", file_id="t1"))["content"].strip() == "conteúdo"
    assert "size limit" in (await run("read", file_id="big"))["error"]
    assert "folder" in (await run("read", file_id="f1"))["error"]
    assert "cannot be read" in (await run("read", file_id="form"))["error"]
    await run("search", query="d'água \\ x")
    q = apis.calls[-1][2]
    assert "name contains 'd\\'água \\\\ x'" in q["q"] and q["includeItemsFromAllDrives"] == "true"
    await run("list")
    assert apis.calls[-1][2]["q"].startswith("'root' in parents")
    assert (await run("drives"))["shared_drives"] == [{"id": "SD1", "name": "Equipe"}]


async def test_drive_writes_never_overwrite_or_delete(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, WORK, allow_write=True)
    apis.files = {"x1": _file("x1", "nota.md"), "P2": _file("P2", "Arquivo morto", FOLDER)}
    run, cards = tool(app, monkeypatch, "gdrive")
    assert "already exists" in (await run("upload", name="nota.md", content="oi", folder_id="P2"))["error"]
    assert "Arquivo morto" in cards[-1] and apis.writes == []  # the card names the folder, not its id
    out = await run("upload", name="nota.md", content="oi", overwrite=True)
    assert out["replaced"] and apis.writes[-1][:2] == ("PATCH", "/upload/drive/v3/files/x1") and "substitui" in cards[-1]
    out = await run("upload", name="nova.md", content="olá")
    assert not out["replaced"] and "olá".encode() in apis.writes[-1][3] and b'"parents": ["root"]' in apis.writes[-1][3]
    n = len(apis.writes)
    for action, args in (("mkdir", {"name": "nota.md"}), ("copy", {"file_id": "x1"}), ("mkdir", {"name": "a/b"})):
        assert (await run(action, **args))["ok"] is False, action
    assert len(apis.writes) == n
    assert (await run("move", file_id="x1", folder_id="P2"))["ok"]
    assert apis.writes[-1][2]["addParents"] == "P2" and apis.writes[-1][2]["removeParents"] == "P1"
    assert "not a folder" in (await run("move", file_id="P2", folder_id="x1"))["error"]
    assert (await run("trash", file_id="x1"))["trashed"] and json.loads(apis.writes[-1][3]) == {"trashed": True}
    assert not any(c[0] == "DELETE" for c in apis.calls)
    assert (await run("share_link", file_id="x1"))["scope"] == "organization"
    assert json.loads(apis.writes[-1][3]) == {
        "type": "domain", "domain": "corp.com", "role": "reader", "allowFileDiscovery": False}
    await run("share_link", file_id="x1", scope="anonymous", type="edit")
    assert "ANÔNIMO" in cards[-1] and "EDIÇÃO" in cards[-1]


async def test_consumer_account_has_no_organization_link(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.files = {"x1": _file("x1", "nota.md")}
    run, _ = tool(app, monkeypatch, "gdrive")
    assert (await run("share_link", file_id="x1"))["code"] == "workspace_required" and apis.writes == []


async def test_sheets(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.files = {"s1": _file("s1", "Vendas")}
    run, cards = tool(app, monkeypatch, "gsheets")
    assert (await run("sheets", file_id="s1"))["sheets"][0]["name"] == "Aba 1"
    assert (await run("read", file_id="s1", sheet="D'Ana", range="A1:B1"))["values"] == [["a", "b"]]
    assert apis.calls[-1][1].endswith("/values/'D''Ana'!A1:B1")
    assert (await run("write", file_id="s1", sheet="Aba 1", range="A1:B1", values=[["novo", 2]]))["ok"]
    assert apis.writes[-1][2] == {"valueInputOption": "RAW"} and "a | b" in cards[-1] and "novo | 2" in cards[-1]
    assert "formulas" in (await run("write", file_id="s1", sheet="Aba 1", range="A1", values=[["=1+1"]]))["error"]
    assert (await run("add_rows", file_id="s1", sheet="Aba 1", values=[["x"]]))["rows_added"] == 1
    assert "Vendas" in cards[-1] and apis.writes[-1][1].endswith("'Aba 1':append")
    apis.cells = [["x"] * 2001]
    assert "too large" in (await run("read", file_id="s1", sheet="Aba 1", range="A1:B1"))["error"]


# --- optional packs: tasks, people, chat ----------------------------------------------


async def test_packs_off_are_refused_before_google_and_before_any_card(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, WORK, allow_write=True)
    for name, action, args in (("gtasks", "list", {}), ("gpeople", "find", {"query": "b"}),
                               ("gchat", "spaces", {}), ("gchat", "send", {"space": "spaces/S1", "text": "oi"})):
        run, cards = tool(app, monkeypatch, name)
        assert (await run(action, **args))["code"] == "pack_disabled" and cards == []
    assert apis.calls == []


async def test_turning_a_pack_off_stops_it_for_accounts_that_granted_it(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, packs=["tasks"])
    run, _ = tool(app, monkeypatch, "gtasks")
    assert (await run("list"))["ok"]
    master = await _login_master(app)
    async with client(app, master) as c:
        assert (await c.put("/admin/google", json={"packs": []})).status_code == 200
    apis.calls.clear()
    assert (await run("list"))["code"] == "pack_disabled" and apis.calls == []


async def test_a_pack_turned_on_later_needs_a_reconnect(tmp_path: Path, monkeypatch) -> None:
    app, _fake, _apis = await setup_apis(tmp_path)
    async with client(app, await _login_master(app)) as c:
        assert (await c.put("/admin/google", json={"packs": ["tasks"]})).status_code == 200
    run, _ = tool(app, monkeypatch, "gtasks")
    assert (await run("list"))["code"] == "scope_not_granted"


async def test_tasks_read_create_update_and_complete(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, packs=["tasks"], allow_write=True)
    run, cards = tool(app, monkeypatch, "gtasks")
    assert (await run("lists"))["lists"] == [{"id": "L1", "name": "Minhas tarefas"}]
    got = await run("list", due_before="2026-02-10")
    assert got["tasks"][0]["due"] == "2026-02-01" and got["tasks"][0]["completed"] is False
    assert apis.calls[-1][1] == "/tasks/v1/lists/@default/tasks"
    assert apis.calls[-1][2]["dueMax"].startswith("2026-02-10T00:00") and cards == []
    assert (await run("create", title="Pagar", due="2026-02-01T23:30:00-03:00"))["created"]
    assert json.loads(apis.writes[0][3])["due"].startswith("2026-02-01")  # the day the user meant, not UTC's
    assert (await run("complete", id="K1", list_id="L1"))["completed"]
    assert apis.writes[1][:2] == ("PATCH", "/tasks/v1/lists/L1/tasks/K1")
    assert "CONCLUIR" in cards[1] and "Pagar conta" in cards[1]
    assert (await run("update", id="K1", notes="n"))["updated"] and "Notas: n" in cards[2]
    assert not (await run("update", id="K1"))["ok"]
    assert not (await run("create", title="x" * 1025))["ok"]
    assert len(apis.writes) == 3


async def test_people_searches_every_source_and_survives_one_failing(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, WORK, packs=["people"])
    run, _ = tool(app, monkeypatch, "gpeople")
    out = await run("find", query="b")
    assert [p["emails"] for p in out["people"]] == [["bob@x.com"], ["bia@corp.com"]]  # duplicates merged
    first = next(c for c in apis.calls if c[1].endswith("searchContacts"))
    assert "query" not in first[2] or first[2]["query"] == ""  # warm-up comes first
    denied = httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}})
    apis.fail = {"searchDirectoryPeople": denied}
    out = await run("find", query="b")
    assert out["ok"] and out["sources_unavailable"] == ["directory"]
    apis.fail = {k: denied for k in ("searchDirectoryPeople", "people:searchContacts", "otherContacts:search")}
    assert (await run("find", query="b"))["ok"] is False


async def test_people_on_a_consumer_account_has_no_directory(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, ANA, packs=["people"])
    run, _ = tool(app, monkeypatch, "gpeople")
    assert (await run("find", query="b"))["people"][0]["name"] == "Bob"
    assert not any("Directory" in c[1] for c in apis.calls)


async def test_chat_reads_and_sends_with_the_participants_on_the_card(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, WORK, packs=["chat"], allow_write=True)
    run, cards = tool(app, monkeypatch, "gchat")
    spaces = (await run("spaces"))["spaces"]
    assert spaces[0]["members"] == ["Bia", "users/2"] and spaces[1]["name"] == "Vendas"
    assert (await run("messages", space="spaces/S1", since="2026-01-01T00:00:00Z"))["messages"][0]["text"] == "oi"
    assert apis.calls[-1][2]["filter"] == 'createTime > "2026-01-01T00:00:00+00:00"'
    assert (await run("send", space="spaces/S1", text="Olá"))["sent"]
    assert "Bia" in cards[0] and "Olá" in cards[0] and WORK["email"] in cards[0]
    assert apis.writes[0][1] == "/v1/spaces/S1/messages" and json.loads(apis.writes[0][3]) == {"text": "Olá"}
    assert not (await run("send", space="spaces/S1/messages/../x", text="a"))["ok"]
    assert not (await run("send", space="spaces/S1", text="é" * 16_000))["ok"]
    assert len(apis.writes) == 1
    assert (await run("send", space="spaces/S1", text="**oi**", format="markdown"))["sent"]
    assert json.loads(apis.writes[-1][3]) == {"text": "**oi**", "markupSyntax": "MARKUP_SYNTAX_MARKDOWN"}
    assert "Formato: Markdown" in cards[-1]


async def test_chat_on_a_consumer_account_is_workspace_required(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, ANA, packs=["chat"], allow_write=True)
    run, cards = tool(app, monkeypatch, "gchat")
    assert (await run("spaces"))["code"] == "workspace_required"
    assert (await run("send", space="S1", text="a"))["code"] == "workspace_required"
    assert cards == [] and apis.calls == []


async def test_an_id_can_never_climb_the_url(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    run, cards = tool(app, monkeypatch, "gcalendar")
    assert not (await run("get", id=".."))["ok"]
    assert not (await run("delete", id=".."))["ok"]
    assert cards == [] and apis.calls == []


async def test_event_dates_all_day_round_trip_and_switching_kind(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.events["E"] = {"id": "E", "summary": "Férias", "start": {"date": "2026-01-10"}, "end": {"date": "2026-01-13"}}
    run, cards = tool(app, monkeypatch, "gcalendar")
    assert (await run("get", id="E"))["event"]["end"] == "2026-01-12"  # the last day, not the day after
    assert (await run("create", subject="F", start="2026-01-10", end="2026-01-12"))["ok"]
    body = json.loads(apis.writes[-1][3])
    assert (body["start"], body["end"]) == ({"date": "2026-01-10"}, {"date": "2026-01-13"})
    assert "Fim: 2026-01-12 (dia inteiro)" in cards[-1]
    assert (await run("update", id="E", start="2026-01-10T09:00", end="2026-01-10T10:00"))["ok"]
    assert json.loads(apis.writes[-1][3])["start"]["date"] is None  # PATCH merges nested fields
    assert (await run("update", id="E", start="2026-01-11", end="2026-01-11"))["ok"]
    assert json.loads(apis.writes[-1][3])["end"] == {"date": "2026-01-12", "dateTime": None, "timeZone": None}


async def test_meet_link_is_added_on_update_but_never_replaced(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path, allow_write=True)
    apis.events["E"] = {"id": "E", "start": {}, "end": {}}
    run, _cards = tool(app, monkeypatch, "gcalendar")
    assert (await run("update", id="E", location="x", online_meeting=True))["ok"]
    assert "conferenceData" in json.loads(apis.writes[-1][3])
    apis.events["E"]["hangoutLink"] = "https://meet"
    assert (await run("update", id="E", location="x", online_meeting=True))["ok"]
    assert "conferenceData" not in json.loads(apis.writes[-1][3])


async def test_holiday_calendar_ids_work(tmp_path: Path, monkeypatch) -> None:
    app, _fake, apis = await setup_apis(tmp_path)
    run, _cards = tool(app, monkeypatch, "gcalendar")
    cal = "pt.brazilian#holiday@group.v.calendar.google.com"
    assert (await run("list", calendar_id=cal, start="2026-01-01", end="2026-02-01"))["ok"]
    assert apis.calls[-1][1] == f"/calendar/v3/calendars/{cal}/events"
