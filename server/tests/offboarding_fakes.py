# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Harness for the offboarding/handover tests: real gateway app (ASGI, no network) +
a fake supervisor whose workers are MockTransport clients over REAL tmp directories
(tree/raw/file/upload/search/sessions behave like the core's routes, including the
realpath guard and file-symlink listing), and record every request they receive."""

from __future__ import annotations

import os
from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

from enterprise_fakes import bootstrap_master, client, make_app, make_user
from nexus_platform_server.supervisor import OffboardedUserError

__all__ = ["World", "build_world", "client"]


class FakeWorker:
    def __init__(self, vault: Path, sessions: dict[str, str] | None = None) -> None:
        self.vault = vault
        vault.mkdir(parents=True, exist_ok=True)
        self.sessions = sessions or {}  # id -> exported markdown
        self.requests: list[tuple[str, str]] = []
        self.writes: list[str] = []
        self.client = httpx.AsyncClient(
            base_url="http://worker", transport=httpx.MockTransport(self._handle)
        )

    # --- core-like behaviour -------------------------------------------------
    def _resolve(self, rel: str) -> Path | None:
        full = Path(os.path.realpath(self.vault / rel.lstrip("/")))
        root = Path(os.path.realpath(self.vault))
        return full if full == root or root in full.parents else None

    def _tree(self) -> list[dict[str, Any]]:
        root = Path(os.path.realpath(self.vault))
        out: list[dict[str, Any]] = []

        def walk(d: Path) -> None:
            for child in sorted(d.iterdir()):
                if child.name.startswith("."):
                    continue
                rel = child.relative_to(root).as_posix()
                if child.is_dir() and not child.is_symlink():
                    out.append({"path": rel, "type": "dir"})
                    walk(child)
                elif child.is_file():  # follows file symlinks, like core.vault.list_tree
                    st = child.stat()
                    out.append({"path": rel, "type": "file", "size": st.st_size, "mtime": st.st_mtime})

        # the core lists via the REAL root; symlinked dirs inside are skipped
        walk(root if root.is_dir() else self.vault)
        return out

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        q = dict(request.url.params)
        if request.method == "GET" and path == "/vault/tree":
            return httpx.Response(200, json=self._tree())
        if request.method == "GET" and path == "/vault/raw":
            full = self._resolve(q.get("path", ""))
            if full is None:
                return httpx.Response(400, json={"detail": "escapes vault root"})
            if not full.is_file():
                return httpx.Response(404, json={"detail": "no such file"})
            return httpx.Response(200, content=full.read_bytes())
        if request.method == "GET" and path == "/vault/search":
            needle = q.get("q", "").lower()
            hits = []
            for p in sorted(self.vault.rglob("*")):  # indexes EVERYTHING, even hidden files
                if p.is_file() and needle and needle in p.read_text(errors="ignore").lower():
                    hits.append({"path": p.relative_to(self.vault).as_posix(), "snippet": needle, "score": 1})
            return httpx.Response(200, json={"results": hits, "q": needle, "count": len(hits)})
        if request.method == "PUT" and path == "/vault/file":
            import json as _json

            body = _json.loads(request.content)
            full = self._resolve(body["path"])
            if full is None:
                return httpx.Response(400, json={"detail": "escapes"})
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(body["content"], encoding="utf-8")
            self.writes.append(body["path"])
            return httpx.Response(204)
        if request.method == "POST" and path == "/vault/upload":
            msg = BytesParser(policy=email_policy).parsebytes(
                b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content
            )
            dest_dir = ""
            for part in msg.iter_parts():
                if part.get_param("name", header="content-disposition") == "path":
                    dest_dir = part.get_content().strip()
            uploaded = []
            for part in msg.iter_parts():
                if part.get_filename():
                    rel = f"{dest_dir}/{part.get_filename()}" if dest_dir else part.get_filename()
                    full = self._resolve(rel)
                    full.parent.mkdir(parents=True, exist_ok=True)
                    full.write_bytes(part.get_payload(decode=True))
                    self.writes.append(rel)
                    uploaded.append({"path": rel})
            return httpx.Response(200, json={"uploaded": uploaded})
        if request.method == "GET" and path == "/sessions":
            archived = q.get("archived") == "true"
            rows = [] if archived else [
                {"id": sid, "title": f"chat {sid}", "created_at": 1_700_000_000, "updated_at": 1_700_000_100}
                for sid in self.sessions
            ]
            return httpx.Response(200, json=rows)
        if request.method == "GET" and path.startswith("/sessions/") and path.endswith("/export"):
            sid = path.split("/")[2]
            if sid not in self.sessions:
                return httpx.Response(404, json={"detail": "nope"})
            return httpx.Response(200, content=self.sessions[sid].encode())
        return httpx.Response(404, json={"detail": f"no fake for {request.method} {path}"})


class FakeSupervisor:
    """Same surface the gateway uses; enforces the offboarded gate like the real one."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self.workers: dict[str, FakeWorker] = {}
        self.ensure_calls: list[tuple[str, bool]] = []
        self.restarted: list[str] = []
        self.tokens: dict[str, str] = {}

    def add(self, user_id: str, worker: FakeWorker) -> None:
        self.workers[user_id] = worker

    async def ensure(self, user_id: str, *, allow_offboarded: bool = False) -> Any:
        self.ensure_calls.append((user_id, allow_offboarded))
        user = self.store.get_user(user_id)
        if not allow_offboarded and user and user["status"] == "offboarded":
            raise OffboardedUserError(user_id)
        w = self.workers.get(user_id)
        if w is None:
            raise RuntimeError(f"no worker for {user_id}")
        return SimpleNamespace(user_id=user_id, client=w.client, active_streams=0)

    def touch(self, _h: Any) -> None:
        pass

    async def restart(self, user_id: str, *, force: bool = False) -> str:
        self.restarted.append(user_id)
        return "not_running"

    def status(self) -> list[dict[str, Any]]:
        return [{"user_id": uid} for uid in self.workers]

    def get_by_token(self, token: str) -> Any:
        uid = self.tokens.get(token)
        return SimpleNamespace(user_id=uid) if uid else None

    async def shutdown(self) -> None:
        pass


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.app = make_app(tmp_path)
        self.platform = self.app.state.platform
        self.store = self.platform.store
        self.sup = FakeSupervisor(self.store)
        self.platform.supervisor = self.sup
        self.master = ""
        self.tokens: dict[str, str] = {}
        self.ids: dict[str, str] = {}

    async def add_user(self, name: str) -> None:
        email = f"{name}@corp.com"
        self.tokens[name] = await make_user(self.app, self.master, email)
        self.ids[name] = self.store.get_user_by_email(email)["id"]
        home = Path(self.store.get_user(self.ids[name])["home_path"])
        self.sup.add(self.ids[name], FakeWorker(home / ".nexus-platform" / "vault"))

    def vault(self, name: str) -> Path:
        return self.sup.workers[self.ids[name]].vault

    def worker(self, name: str) -> FakeWorker:
        return self.sup.workers[self.ids[name]]

    def c(self, who: str | None = None) -> httpx.AsyncClient:
        token = self.master if who == "master" else self.tokens.get(who or "")
        return client(self.app, token)

    async def offboard(self, name: str, reason: str = "left the company") -> httpx.Response:
        async with self.c("master") as m:
            r = await m.post(f"/admin/users/{self.ids[name]}/status", json={"status": "disabled"})
            assert r.status_code == 200, r.text
            return await m.post(f"/admin/offboarding/users/{self.ids[name]}/offboard", json={"reason": reason})

    async def grant(self, source: str, recipient: str, *, history: bool = False) -> dict[str, Any]:
        async with self.c("master") as m:
            r = await m.post(
                f"/admin/offboarding/users/{self.ids[source]}/grants",
                json={"recipient_user_id": self.ids[recipient], "reason": "knowledge transfer",
                      "include_history": history},
            )
            assert r.status_code == 200, r.text
            return r.json()


def seed_source(w: World, name: str) -> None:
    """A vault with notes, a binary, and every kind of thing that must stay hidden."""
    v = w.vault(name)
    (v / "notes" / "sub").mkdir(parents=True)
    (v / "docs").mkdir()
    (v / "notes" / "a.md").write_text("# A\nalpha project notes\n")
    (v / "notes" / "b.md").write_text("# B\nbeta alpha\n")
    (v / "notes" / "sub" / "c.md").write_text("# C\ngamma\n")
    (v / "docs" / "scan.pdf").write_bytes(b"%PDF-1.4\x00\x01binary bytes")
    (v / "docs" / "report final.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    # vault scaffolding (hidden from handover as noise, not as a secret)
    (v / "_system").mkdir()
    (v / "_system" / "index.md").write_text("# index alpha\n")
    (v / "Calendars").mkdir()
    (v / "Calendars" / "work.md").write_text("# calendar alpha\n")
    # must never be listed/readable/importable
    (v / ".env").write_text("OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwx alpha\n")
    (v / "notes" / ".env").write_text("TOKEN=alpha\n")
    (v / "config.toml").write_text("password = 'alpha'\n")
    (v / "docs" / "passwords.md").write_text("alpha: hunter2\n")
    (v / "docs" / "cache.sqlite").write_bytes(b"SQLite format 3\x00alpha")
    (v / ".nexus-platform").mkdir()
    (v / ".nexus-platform" / "state.md").write_text("alpha internal\n")
    outside = w.tmp / "outside"
    outside.mkdir(exist_ok=True)
    (outside / "leak.txt").write_text("alpha from outside the vault\n")
    os.symlink(outside / "leak.txt", v / "notes" / "leak.md")
    os.symlink(v / "notes" / "a.md", v / "notes" / "alias.md")  # symlink inside the vault: still hidden


async def build_world(tmp_path: Path, users: tuple[str, ...] = ("dana", "lee", "eve")) -> World:
    w = World(tmp_path)
    w.master = await bootstrap_master(w.app)
    me = w.store.get_user_by_email("root@corp.com")
    w.ids["master"] = me["id"]
    w.sup.add(me["id"], FakeWorker(Path(me["home_path"]) / ".nexus-platform" / "vault"))
    for u in users:
        await w.add_user(u)
    seed_source(w, users[0])
    return w
