# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Fake Google (OAuth endpoints + identity) for the connector tests. No network."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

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
