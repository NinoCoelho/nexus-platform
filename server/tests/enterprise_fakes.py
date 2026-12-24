# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""FAKE IdP (Entra) and Graph for the Phase 5 tests — everything via
httpx.MockTransport; no network traffic, no real credentials."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from nexus_platform_server.app import create_app
from nexus_platform_server.enterprise_config import (
    EnterpriseConfig,
    KbConfig,
    OidcConfig,
    SharepointConfig,
)

from conftest import make_config

TID = "11111111-2222-3333-4444-555555555555"
CLIENT_ID = "app-client-id"
IDP = "https://idp.test"
AUTHORITY = f"{IDP}/{TID}/v2.0"
GRAPH = "https://graph.test/v1.0"
SECRET = "super-secret-value-123"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class FakeIdp:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "kid-1"
        self.codes: dict[str, dict[str, Any]] = {}
        self.token_posts: list[dict[str, str]] = []

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        jwk.update({"kid": self.kid, "use": "sig", "alg": "RS256"})
        return {"keys": [jwk]}

    def id_token(self, _n: str, *, bad_sig: bool = False, alg: str = "RS256", **over: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": AUTHORITY, "aud": CLIENT_ID, "exp": now + 300, "iat": now, "nbf": now,
            "nonce": _n, "sub": "sub-1", "oid": "oid-user-1", "tid": TID,
            "preferred_username": "ana@corp.com", "email": "ana@corp.com", "groups": [],
        }
        claims.update(over)
        claims = {k: v for k, v in claims.items() if v is not None}
        key = self.other_key if bad_sig else self.key
        if alg == "HS256":
            return jwt.encode(claims, "x" * 40, algorithm="HS256", headers={"kid": self.kid})
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": self.kid})

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url).split("?")[0]
        if url == f"{AUTHORITY}/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": AUTHORITY,
                "authorization_endpoint": f"{IDP}/{TID}/oauth2/v2.0/authorize",
                "token_endpoint": f"{IDP}/{TID}/oauth2/v2.0/token",
                "jwks_uri": f"{IDP}/{TID}/discovery/v2.0/keys",
            })
        if url == f"{IDP}/{TID}/discovery/v2.0/keys":
            return httpx.Response(200, json=self.jwks())
        if url == f"{IDP}/{TID}/oauth2/v2.0/token" and request.method == "POST":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_posts.append(form)
            if form.get("grant_type") == "client_credentials":
                return httpx.Response(200, json={"access_token": "graph-app-token", "expires_in": 3600})
            entry = self.codes.get(form.get("code", ""))
            if (
                not entry
                or form.get("client_secret") != SECRET
                or b64url(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
                != entry["challenge"]
            ):
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"id_token": entry["id_token"]})
        return None


class FakeDirectory:
    """Directory Graph: oid → {enabled, groups}; missing = 404."""

    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.fail_oids: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if not url.startswith(GRAPH):
            return None
        path = urlparse(url).path.removeprefix("/v1.0")
        parts = path.strip("/").split("/")
        if parts[0] != "users":
            return None
        oid = parts[1]
        if oid in self.fail_oids:
            return httpx.Response(503, json={})
        u = self.users.get(oid)
        if request.method == "GET":
            if u is None:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"id": oid, "accountEnabled": u["enabled"]})
        if parts[2] == "getMemberObjects":
            return httpx.Response(200, json={"value": u["groups"] if u else []})
        return None




def make_app(tmp_path: Path, *, oidc: dict[str, Any] | None = None,
             sharepoint: dict[str, Any] | None = None) -> FastAPI:
    base = make_config(tmp_path / "platform")
    ent = EnterpriseConfig(
        oidc=OidcConfig.from_raw({
            "enabled": True, "tenant": TID, "client_id": CLIENT_ID, "authority": AUTHORITY,
            "allowed_domains": ["corp.com"], "auto_provision": True, "graph_base": GRAPH,
            **(oidc or {}),
        }),
        sharepoint=SharepointConfig.from_raw({
            "enabled": True, "tenant": TID, "client_id": CLIENT_ID, "login_host": IDP,
            "graph_base": GRAPH, "sites": ["corp.sharepoint.test:/sites/rh"],
            **(sharepoint or {}),
        }),
        kb=KbConfig(),
    )
    return create_app(dataclasses.replace(base, enterprise=ent))


def install_transport(app: FastAPI, *handlers: Any) -> None:
    """All of the gateway's external calls go through `handlers` (each one
    returns a Response or None); the rest is 599 — nothing escapes to the network."""

    def _dispatch(request: httpx.Request) -> httpx.Response:
        for h in handlers:
            resp = h(request)
            if resp is not None:
                return resp
        return httpx.Response(599, json={"error": f"no mock for {request.url}"})

    app.state.platform.enterprise.http_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(_dispatch)
    )


def client(app: FastAPI, token: str | None = None) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gw.test", headers=headers,
        follow_redirects=False,
    )


async def bootstrap_master(app: FastAPI) -> str:
    async with client(app) as c:
        r = await c.post("/auth/bootstrap", json={"email": "root@corp.com", "password": "pw-root-123"})
        return r.json()["token"]


async def make_user(app: FastAPI, master: str, email: str, plan_id: str | None = None) -> str:
    """Invite + accept → the user's token."""
    async with client(app, master) as m:
        inv = (await m.post("/admin/invites", json={"email": email, "plan_id": plan_id})).json()
    async with client(app) as a:
        return (await a.post("/auth/accept", json={"token": inv["token"], "password": "pw-user-123"})).json()["token"]


async def sso(app: FastAPI, idp: FakeIdp, **claims: Any) -> httpx.Response:
    """Full browser: /login → IdP (simulated) → /callback. Returns the callback."""
    opts = {k: claims.pop(k) for k in ("bad_sig", "alg", "tamper_nonce") if k in claims}
    async with client(app) as c:
        r = await c.get("/auth/oidc/login")
        assert r.status_code == 302, r.text
        q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
        assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
        nonce = "WRONG" if opts.pop("tamper_nonce", False) else q["nonce"]
        code = f"code-{len(idp.codes)}"
        idp.codes[code] = {
            "challenge": q["code_challenge"],
            "id_token": idp.id_token(nonce, **opts, **claims),
        }
        return await c.get("/auth/oidc/callback", params={"code": code, "state": q["state"]})


async def exchange(app: FastAPI, callback: httpx.Response) -> httpx.Response:
    loc = callback.headers["location"]
    code = parse_qs(urlparse(loc).query)["oidc_code"][0]
    async with client(app) as c:
        return await c.post("/auth/oidc/exchange", json={"code": code})


# --- minimal Office/PDF files ------------------------------------------------


def make_docx(paragraphs: list[tuple[str, str]], table: list[list[str]] | None = None) -> bytes:
    import io
    import zipfile

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = ""
    for style, text in paragraphs:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body += f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"
    if table:
        body += "<w:tbl>"
        for row in table:
            body += "<w:tr>" + "".join(
                f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row
            ) + "</w:tr>"
        body += "</w:tbl>"
    xml = f'<?xml version="1.0"?><w:document {ns}><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def make_xlsx(rows: list[list[str]], sheet: str = "Orcamento") -> bytes:
    import io
    import zipfile

    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    strings: list[str] = []
    xml_rows = ""
    for r, row in enumerate(rows, 1):
        cells = ""
        for c, val in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if val.replace(".", "", 1).isdigit():
                cells += f'<c r="{ref}"><v>{val}</v></c>'
            else:
                strings.append(val)
                cells += f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>'
        xml_rows += f"<row r='{r}'>{cells}</row>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", f'<workbook {ns}><sheets><sheet name="{sheet}"/></sheets></workbook>')
        zf.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        zf.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{xml_rows}</sheetData></worksheet>")
    return buf.getvalue()


def make_pptx(slides: list[list[str]]) -> bytes:
    import io
    import zipfile

    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, paras in enumerate(slides, 1):
            body = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in paras)
            zf.writestr(f"ppt/slides/slide{i}.xml", f"<p {ns}>{body}</p>")
    return buf.getvalue()


def make_pdf(text: str) -> bytes:
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        None,
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET"
    objs[3] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


# --- SharePoint/Graph falso ------------------------------------------------------

SITE = "corp.sharepoint.test:/sites/rh"
SITE_WEB = "https://corp.sharepoint.test/sites/rh"
DRIVE = "drive-1"


def perm_user(oid: str, email: str, role: str = "read") -> dict[str, Any]:
    return {"roles": [role], "grantedToV2": {"user": {"id": oid, "email": email, "displayName": email}}}


def perm_group(gid: str, role: str = "read") -> dict[str, Any]:
    return {"roles": [role], "grantedToV2": {"group": {"id": gid, "displayName": "g"}}}


class FakeSharePoint:
    """One site, one library; mutable items; delta with token; injectable failures."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.pending: list[str] = []  # ids to report in the next delta
        self.deleted_pending: list[str] = []
        self.perm_fail: set[str] = set()
        self.downloads: list[str] = []
        self.delta_requests: list[str] = []
        self.cdn_auth_headers: list[str | None] = []
        self.gone_once = False
        self.version = 0
        self.listing_status = 200

    def add(self, item_id: str, name: str, data: bytes, perms: list[dict[str, Any]],
            folder: str = "Shared Documents", mtime: str = "2026-01-01T00:00:00Z") -> None:
        self.items[item_id] = {
            "id": item_id, "name": name, "data": data, "perms": perms, "mtime": mtime,
            "webUrl": f"{SITE_WEB}/{folder}/{name}".replace(" ", "%20"),
        }
        self.pending.append(item_id)

    def modify(self, item_id: str, data: bytes, mtime: str) -> None:
        self.items[item_id].update(data=data, mtime=mtime)
        self.pending.append(item_id)

    def remove(self, item_id: str) -> None:
        self.items.pop(item_id)
        self.deleted_pending.append(item_id)

    def _delta_page(self) -> dict[str, Any]:
        self.version += 1
        values = [
            {"id": "root", "name": "root", "folder": {}},
            *[
                {
                    "id": i, "name": self.items[i]["name"], "file": {}, "size": len(self.items[i]["data"]),
                    "lastModifiedDateTime": self.items[i]["mtime"], "webUrl": self.items[i]["webUrl"],
                }
                for i in dict.fromkeys(self.pending) if i in self.items
            ],
            *[{"id": i, "deleted": {"state": "deleted"}} for i in self.deleted_pending],
        ]
        self.pending, self.deleted_pending = [], []
        return {"value": values, "@odata.deltaLink": f"{GRAPH}/drives/{DRIVE}/root/delta?token=T{self.version}"}

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if url.startswith("https://cdn.test/"):
            self.cdn_auth_headers.append(request.headers.get("authorization"))
            return httpx.Response(200, content=self.items[url.rsplit("/", 1)[1]]["data"])
        if not url.startswith(GRAPH):
            return None
        path = urlparse(url).path.removeprefix("/v1.0")
        if path in ("/sites/getAllSites", "/sites"):
            if self.listing_status != 200:
                return httpx.Response(self.listing_status, json={"error": {"message": "nope"}})
            return httpx.Response(200, json={"value": [
                {"id": "site-1", "displayName": "RH", "webUrl": SITE_WEB},
                {"id": "p", "displayName": "Ana", "isPersonalSite": True,
                 "webUrl": "https://corp-my.sharepoint.test/personal/ana"},
            ]})
        if path == f"/sites/{SITE}":
            return httpx.Response(200, json={"id": "site-1", "webUrl": SITE_WEB})
        if path == "/sites/site-1/drives":
            return httpx.Response(200, json={"value": [
                {"id": DRIVE, "name": "Documents", "driveType": "documentLibrary"},
                {"id": "drive-x", "name": "Hidden", "driveType": "documentLibrary"},
            ]})
        if path == f"/drives/{DRIVE}/root/delta":
            self.delta_requests.append(url)
            if self.gone_once and "token=" in url:
                self.gone_once = False
                return httpx.Response(410, json={"error": {"code": "resyncRequired"}})
            return httpx.Response(200, json=self._delta_page())
        parts = path.strip("/").split("/")
        if parts[:2] == ["drives", DRIVE] and parts[2] == "items":
            item_id = parts[3]
            if parts[4] == "permissions":
                if item_id in self.perm_fail:
                    return httpx.Response(500, json={})
                return httpx.Response(200, json={"value": self.items[item_id]["perms"]})
            if parts[4] == "content":
                self.downloads.append(item_id)
                return httpx.Response(302, headers={"location": f"https://cdn.test/dl/{item_id}"})
        return None
