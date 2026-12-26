# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Fake Google (OAuth endpoints + identity) for the connector tests. No network."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from enterprise_fakes import SECRET, bootstrap_master, client, install_transport, make_app

GCLIENT = "gclient.apps.googleusercontent.com"
ANA = {"sub": "1001", "email": "ana@gmail.com"}
WORK = {"sub": "2002", "email": "ana@corp.com", "hd": "corp.com"}


class FakeGoogle:
    """One authorization code per account e-mail; records token and revoke calls."""

    def __init__(self) -> None:
        self.people = {p["email"]: p for p in (ANA, WORK)}
        self.token_posts: list[dict[str, str]] = []
        self.revoked: list[str] = []
        self.granted: str | None = None  # what the user ticked (None = everything asked)
        self.asked = ""
        self.dead: set[str] = set()  # refresh tokens Google no longer accepts
        self.rotate_to: str | None = None
        self.omit_refresh = False
        self.issued = 0

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url).split("?")[0]
        if url == "https://oauth2.googleapis.com/revoke":
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200, json={})
        if url == "https://openidconnect.googleapis.com/v1/userinfo":
            email = request.headers["authorization"].split("|")[1]
            return httpx.Response(200, json=self.people[email])
        if url != "https://oauth2.googleapis.com/token":
            return None
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.token_posts.append(form)
        if form.get("client_secret") != SECRET:
            return httpx.Response(401, json={"error": "invalid_client", "error_description": "LEAK-ME"})
        bad = httpx.Response(400, json={"error": "invalid_grant", "error_description": "LEAK-ME"})
        self.issued += 1
        if form["grant_type"] == "refresh_token":
            token = form["refresh_token"]
            if token in self.dead:
                return bad
            out = {"access_token": f"at{self.issued}|{token.split('|')[1]}", "expires_in": 3600}
            return httpx.Response(200, json=out | ({"refresh_token": self.rotate_to} if self.rotate_to else {}))
        email = form.get("code", "").removeprefix("code-")
        if email not in self.people or not form.get("code_verifier"):
            return bad
        out = {"access_token": f"at{self.issued}|{email}", "expires_in": 3600,
               "scope": self.asked if self.granted is None else self.granted}
        return httpx.Response(200, json=out if self.omit_refresh else out | {"refresh_token": f"rt{self.issued}|{email}"})


async def setup_google(tmp_path: Path, **cfg):
    app, fake = make_app(tmp_path), FakeGoogle()
    install_transport(app, fake.handle)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        r = await m.put("/admin/google", json={
            "enabled": True, "client_id": GCLIENT, "client_secret": SECRET,
            "redirect_uri": "http://gw.test/google/callback", **cfg,
        })
        assert r.status_code == 200, r.text
        assert SECRET not in r.text and r.json()["secret_configured"] is True  # write-only
    app.state.platform.store.create_plan(
        "google", "Google", None, 25, 0, 20, "pool", json.dumps({"can_google": True, "can_workflows": True}))
    return app, fake, master


async def connect(app, fake: FakeGoogle, token: str, who: dict, *, account: str = "") -> str:
    """Full consent in one browser. Returns the callback's redirect target."""
    async with client(app, token) as c:
        r = await c.post("/google/connect", json={"account": account})
        assert r.status_code == 200, r.text
        q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
        fake.asked = q["scope"]
        cb = await c.get("/google/callback", params={"code": f"code-{who['email']}", "state": q["state"]})
        return cb.headers["location"]


def uid_of(app, email: str) -> str:
    estore = app.state.platform.enterprise.estore
    return estore._one("SELECT id FROM users WHERE email=?", (email,))["id"]


def b64(text: str | bytes) -> str:
    return base64.urlsafe_b64encode(text.encode() if isinstance(text, str) else text).decode().rstrip("=")


def mail(mid: str, *, subject="Contrato", sender="Bob <bob@x.com>", to="ana@gmail.com", labels=("INBOX", "UNREAD"),
         body="corpo do e-mail", at=1_767_225_600_000, parts=None, **headers) -> dict:
    heads = {"Subject": subject, "From": sender, "To": to, "Message-ID": f"<{mid}@x.com>", **headers}
    payload = {"mimeType": "multipart/mixed" if parts else "text/plain",
               "headers": [{"name": k.replace("_", "-"), "value": v} for k, v in heads.items()]}
    payload |= {"parts": parts} if parts else {"partId": "", "body": {"data": b64(body)}}
    return {"id": mid, "threadId": f"T-{mid}", "labelIds": list(labels), "snippet": body[:50],
            "internalDate": str(at), "payload": payload}


class FakeApis:
    """In-memory Gmail/Calendar/Drive/Sheets. ``calls`` keeps (method, path, query, body)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict, bytes]] = []
        self.mail: dict[str, dict] = {}
        self.events: dict[str, dict] = {}
        self.files: dict[str, dict] = {}
        self.content: dict[str, bytes] = {}
        self.cells: list[list] = [["a", "b"]]
        self.fail: dict[str, httpx.Response | list] = {}  # path suffix -> forced answer(s)
        self.accounts: list[str] = []  # who each call acted as

    @property
    def writes(self) -> list[tuple[str, str, dict, bytes]]:
        return [c for c in self.calls if c[0] != "GET" and not c[1].endswith("/freeBusy")]

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = request.url
        if url.host not in (
                "gmail.googleapis.com", "www.googleapis.com", "sheets.googleapis.com", "tasks.googleapis.com",
                "people.googleapis.com", "chat.googleapis.com"):
            return None
        self.accounts.append(request.headers["authorization"].split("|")[1])
        path = unquote(url.raw_path.decode().split("?")[0])
        q = {k: v if len(v) > 1 else v[0] for k, v in parse_qs(url.query.decode()).items()}
        self.calls.append((request.method, path, q, request.content))
        for suffix, forced in self.fail.items():
            if path.endswith(suffix) and forced:
                return forced.pop(0) if isinstance(forced, list) else forced
        work = {"tasks": self._tasks, "people": self._people, "chat": self._chat}.get(url.host.split(".")[0])
        out = work(request.method, path, q) if work else self._route(request.method, path, q, request.content)
        if out is None:
            return httpx.Response(404, json={"error": {"code": 404, "message": "LEAK-ME", "errors": [{"reason": "notFound"}]}})
        return httpx.Response(200, content=out) if isinstance(out, bytes) else httpx.Response(200, json=out)

    def _route(self, method: str, path: str, q: dict, body: bytes) -> dict | bytes | None:
        if path.startswith("/gmail/v1/users/me/"):
            return self._gmail(method, path.removeprefix("/gmail/v1/users/me/").split("/"), q)
        if path.startswith("/calendar/v3/"):
            return self._calendar(method, path.removeprefix("/calendar/v3/").split("/"), body)
        if path.startswith("/v4/spreadsheets/"):
            if "/values/" not in path:
                return {"properties": {"title": "Plan"}, "sheets": [{"properties": {"title": "Aba 1"}}]}
            return {"range": path.rsplit("/", 1)[1], "values": self.cells, "updatedCells": 2}
        return self._drive(method, path.removeprefix("/upload").removeprefix("/drive/v3/").split("/"), q, body)

    def _tasks(self, method: str, path: str, _q: dict) -> dict:
        task = {"id": "K1", "title": "Pagar conta", "due": "2026-02-01T00:00:00.000Z", "status": "needsAction"}
        if path.endswith("/@me/lists"):
            return {"items": [{"id": "L1", "title": "Minhas tarefas"}]}
        return {"items": [task]} if path.endswith("/tasks") and method == "GET" else task

    def _people(self, _m: str, path: str, q: dict) -> dict:
        bob = {"names": [{"displayName": "Bob"}], "emailAddresses": [{"value": "bob@x.com"}]}
        if path.endswith("searchDirectoryPeople"):
            return {"people": [{"names": [{"displayName": "Bia"}], "emailAddresses": [{"value": "bia@corp.com"}]}]}
        return {"results": [{"person": bob}]} if q.get("query") else {}

    def _chat(self, method: str, path: str, _q: dict) -> dict:
        if path.endswith("/members"):
            return {"memberships": [{"member": {"name": "users/1", "displayName": "Bia"}}, {"member": {"name": "users/2"}}]}
        if path.endswith("/messages"):
            return {"name": "spaces/S1/messages/M9"} if method == "POST" else {"messages": [
                {"name": "spaces/S1/messages/M1", "text": "oi", "sender": {"name": "users/2"}, "createTime": "T"}]}
        dm = {"name": "spaces/S1", "spaceType": "DIRECT_MESSAGE"}
        return {"spaces": [dm, {"name": "spaces/S2", "displayName": "Vendas", "spaceType": "SPACE"}]} \
            if path.endswith("/spaces") else dm

    def _gmail(self, method: str, p: list[str], q: dict) -> dict | None:
        if p == ["labels"]:
            return {"labels": [{"id": "INBOX", "name": "INBOX", "type": "system"},
                               {"id": "Label_7", "name": "Clientes", "type": "user"}]}
        if p == ["messages"]:
            return {"messages": [{"id": i} for i in self.mail]}
        if method == "POST":
            return {"id": "NEW"}
        if len(p) == 4:
            return {"data": b64(self.content[p[3]])}
        return self.mail.get(p[1]) if p[0] == "messages" else None

    def _calendar(self, method: str, p: list[str], body: bytes) -> dict | None:
        if p == ["freeBusy"]:
            return {"calendars": {i["id"]: {"busy": []} for i in json.loads(body)["items"]}}
        if p == ["users", "me", "calendarList"]:
            return {"items": [{"id": "ana@gmail.com", "summary": "Ana", "primary": True}]}
        if len(p) == 3:
            return {"id": "EV9"} if method == "POST" else {"items": list(self.events.values())}
        return {} if method == "DELETE" else self.events.get(p[3])

    def _drive(self, method: str, p: list[str], q: dict, body: bytes) -> dict | bytes | None:
        if p == ["drives"]:
            return {"drives": [{"id": "SD1", "name": "Equipe"}]}
        if p == ["files"] and method == "GET":
            name = re.search(r"and name = '((?:[^'\\]|\\.)*)'", q["q"])
            rows = [f for f in self.files.values() if not name or f["name"] == name.group(1).replace("\\'", "'")]
            return {"files": rows}
        if p == ["files"]:
            return {"id": "NEWF", "name": "n", "webViewLink": "https://d/n"}
        if p[1] not in self.files:
            return None
        if p[-1] == "export" or q.get("alt") == "media":
            return self.content[p[1]]
        return {"permissions": []} if p[-1] == "permissions" else self.files[p[1]]


def act_as(app, email: str):
    """Pretend the user's worker is running: any instance token resolves to that user."""
    uid = uid_of(app, email)
    app.state.platform.supervisor.get_by_token = lambda _t: SimpleNamespace(user_id=uid)
    return uid


def tool(app, monkeypatch, name: str, *, approve: str | None = None):
    """The real worker tool talking to the real gateway. Returns (run, approval cards)."""
    from nexus_platform_worker import google_tools
    from platform_core.connections import openapi_adapter

    cards: list[str] = []

    async def ask(prompt: str) -> str | None:
        cards.append(prompt)
        return approve

    monkeypatch.setattr(openapi_adapter, "request_approval", ask)
    monkeypatch.setattr(google_tools, "httpx", SimpleNamespace(
        AsyncClient=lambda **_kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=app))))
    handler = google_tools.make_handler("http://gw.test", "inst", name)

    async def run(action: str, **args) -> dict:
        return json.loads(await handler({"action": action, **args}))

    return run, cards


async def setup_apis(tmp_path: Path, *people: dict, **cfg):
    """Gateway with a connected user (master) and in-memory Google APIs."""
    app, fake, master = await setup_google(tmp_path, **cfg)
    apis = FakeApis()
    install_transport(app, fake.handle, apis.handle)
    for who in people or (ANA,):
        assert await connect(app, fake, master, who) == "/?google=connected"
    act_as(app, "root@corp.com")
    return app, fake, apis
