# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Knowledge index (global KB + SharePoint) and the Knowledge Base.

ONE SQLite/FTS5 index (`knowledge.db`, separate from the user vaults) holds
documents from two sources:

  * ``kb``  — markdown files in ``<data_dir>/kb/<space>/…`` (written by
    master/kb-editor; READ by group grant on the space);
  * ``sp``  — SharePoint (Graph connector); READ only for whoever has, in the
    document's ACL, any of their Entra identities (UPN/oid/groups).

Authorization is applied IN THE QUERY (SQL clause of the MATCH itself): nothing is
fetched and filtered afterwards — the LIMIT never "spends" rows the user
cannot see and a document without grant/ACL is invisible (fail closed).

Citation: ``kb://<space>/<path>.md`` and ``kb://sp/<library>/<path>``.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .enterprise_store import EnterpriseStore

SP_NS = "sp"  # space reserved for SharePoint in the kb:// URI
_SPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_CHUNK_CHARS = 1200
_MAX_DEPTH = 8

_DDL = """
CREATE TABLE IF NOT EXISTS kdocs(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, ns TEXT NOT NULL, path TEXT NOT NULL,
  title TEXT NOT NULL, url TEXT NOT NULL DEFAULT '', ext_id TEXT NOT NULL DEFAULT '',
  mtime TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
  acl_state TEXT NOT NULL DEFAULT 'ok', acl_checked_at TEXT NOT NULL DEFAULT '',
  UNIQUE(source, ns, path)
);
CREATE INDEX IF NOT EXISTS kdocs_ext ON kdocs(ns, ext_id);
CREATE TABLE IF NOT EXISTS kchunks(
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL, seq INTEGER NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS kchunks_doc ON kchunks(doc_id);
CREATE TABLE IF NOT EXISTS kacl(
  doc_id INTEGER NOT NULL, identity TEXT NOT NULL, PRIMARY KEY(doc_id, identity)
);
CREATE VIRTUAL TABLE IF NOT EXISTS kfts USING fts5(
  body, title, tokenize='porter unicode61 remove_diacritics 2'
);
"""


class KbError(Exception):
    """KB domain error; `status` is the suggested HTTP status."""

    def __init__(
        self,
        message: str,
        status: int = 400,
        *,
        code: str = "kb_invalid",
        params: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code  # stable so the UI can translate (`err.<code>`); message = English fallback
        self.params = params or {}


@dataclass(frozen=True)
class Access:
    """What a user can read — computed per request, never cached."""

    kb_all: bool = False
    kb_spaces: frozenset[str] = frozenset()
    identities: frozenset[str] = frozenset()  # SharePoint: upn:/oid:/grp:
    sp_fresh_after: str = ""  # ISO: an ACL older than this is not valid ('' = no expiry)

    @property
    def empty(self) -> bool:
        return not self.kb_all and not self.kb_spaces and not self.identities


def chunk_text(text: str, limit: int = _CHUNK_CHARS) -> list[str]:
    """Split by paragraphs (preserving headings) into blocks of ~limit chars."""
    out: list[str] = []
    cur = ""
    for para in re.split(r"\n{2,}", text.strip()):
        para = para.strip()
        if not para:
            continue
        pos = 0  # walk by index: re-slicing the remainder is quadratic on huge paragraphs
        while len(para) - pos > limit:  # giant paragraph: cut at a whitespace boundary
            cut = para.rfind(" ", pos, pos + limit) - pos
            cut = cut if cut > limit // 2 else limit
            if cur:
                out.append(cur)
                cur = ""
            out.append(para[pos:pos + cut].strip())
            pos += cut
            while pos < len(para) and para[pos].isspace():
                pos += 1
        para = para[pos:]
        if cur and len(cur) + len(para) + 2 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        out.append(cur)
    return out


def _tokens(query: str) -> list[str]:
    return [t for t in re.findall(r"\w+", query, re.UNICODE) if t][:12]


class KnowledgeIndex:
    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self.write_lock = threading.RLock()
        with self.write_lock:
            self._c.executescript(_DDL)
            # Search rows without a chunk (chunks deleted by hand in the database) would
            # collide with the reused chunk ids and make every new write fail.
            self._c.execute("DELETE FROM kfts WHERE rowid NOT IN (SELECT id FROM kchunks)")
            self._c.commit()

    @property
    def _c(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self._path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_size_limit=16777216")
            self._local.conn = conn
        return conn

    # write -----------------------------------------------------------------
    def checkpoint(self) -> None:
        """Folds the WAL back into the database (bulk writers call it between batches)."""
        with self.write_lock:
            self._c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    def _drop_chunks(self, doc_id: int) -> None:
        for r in self._c.execute("SELECT id FROM kchunks WHERE doc_id=?", (doc_id,)).fetchall():
            self._c.execute("DELETE FROM kfts WHERE rowid=?", (r["id"],))
        self._c.execute("DELETE FROM kchunks WHERE doc_id=?", (doc_id,))

    def upsert_doc(
        self, source: str, ns: str, path: str, title: str, body: str, *,
        url: str = "", ext_id: str = "", mtime: str = "",
        acl: list[str] | None = None, acl_checked_at: str = "",
    ) -> int:
        """Reindexes the whole document. For `sp`, `acl` is REQUIRED in the
        call (empty list = nobody sees it): the caller never indexes without having
        resolved the ACL."""
        c = self._c
        with self.write_lock, c:  # commits, or rolls back on error
            row = c.execute(
                "SELECT id FROM kdocs WHERE source=? AND ns=? AND path=?", (source, ns, path)
            ).fetchone()
            state = "ok" if (source == "kb" or acl) else "unresolved"
            if row:
                doc_id = int(row["id"])
                self._drop_chunks(doc_id)
                c.execute(
                    "UPDATE kdocs SET title=?, url=?, ext_id=?, mtime=?, body=?, acl_state=?,"
                    " acl_checked_at=? WHERE id=?",
                    (title, url, ext_id, mtime, body, state, acl_checked_at, doc_id),
                )
            else:
                cur = c.execute(
                    "INSERT INTO kdocs(source,ns,path,title,url,ext_id,mtime,body,acl_state,"
                    "acl_checked_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (source, ns, path, title, url, ext_id, mtime, body, state, acl_checked_at),
                )
                doc_id = int(cur.lastrowid or 0)
            for seq, text in enumerate(chunk_text(body) or [title]):
                cur = c.execute(
                    "INSERT INTO kchunks(doc_id,seq,text) VALUES(?,?,?)", (doc_id, seq, text)
                )
                c.execute(
                    "INSERT INTO kfts(rowid, body, title) VALUES(?,?,?)",
                    (cur.lastrowid, text, title),
                )
            self._write_acl(doc_id, acl or [])
            return doc_id

    def _write_acl(self, doc_id: int, identities: list[str]) -> None:
        self._c.execute("DELETE FROM kacl WHERE doc_id=?", (doc_id,))
        for ident in sorted({i for i in identities if i}):
            self._c.execute("INSERT INTO kacl(doc_id,identity) VALUES(?,?)", (doc_id, ident))

    def set_acl(self, doc_id: int, identities: list[str], checked_at: str) -> None:
        with self.write_lock, self._c:
            self._write_acl(doc_id, identities)
            self._c.execute(
                "UPDATE kdocs SET acl_state=?, acl_checked_at=? WHERE id=?",
                ("ok" if identities else "unresolved", checked_at, doc_id),
            )

    def delete_doc_id(self, doc_id: int) -> None:
        with self.write_lock, self._c:
            self._drop_chunks(doc_id)
            self._c.execute("DELETE FROM kacl WHERE doc_id=?", (doc_id,))
            self._c.execute("DELETE FROM kdocs WHERE id=?", (doc_id,))

    def delete_doc(self, source: str, ns: str, path: str) -> bool:
        row = self._c.execute(
            "SELECT id FROM kdocs WHERE source=? AND ns=? AND path=?", (source, ns, path)
        ).fetchone()
        if row:
            self.delete_doc_id(int(row["id"]))
        return bool(row)

    def delete_by_ext_id(self, ns: str, ext_id: str) -> int:
        rows = self._c.execute(
            "SELECT id FROM kdocs WHERE ns=? AND ext_id=?", (ns, ext_id)
        ).fetchall()
        for r in rows:
            self.delete_doc_id(int(r["id"]))
        return len(rows)

    def delete_ns(self, source: str, ns: str) -> int:
        rows = self._c.execute(
            "SELECT id FROM kdocs WHERE source=? AND ns=?", (source, ns)
        ).fetchall()
        for r in rows:
            self.delete_doc_id(int(r["id"]))
        return len(rows)

    # read -----------------------------------------------------------------
    def find(self, source: str, ns: str, path: str) -> dict[str, Any] | None:
        row = self._c.execute(
            "SELECT * FROM kdocs WHERE source=? AND ns=? AND path=?", (source, ns, path)
        ).fetchone()
        return dict(row) if row else None

    def find_by_ext_id(self, ns: str, ext_id: str) -> dict[str, Any] | None:
        row = self._c.execute(
            "SELECT * FROM kdocs WHERE ns=? AND ext_id=?", (ns, ext_id)
        ).fetchone()
        return dict(row) if row else None

    def docs_for_ns(self, source: str, ns: str) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self._c.execute(
                "SELECT id, path, title, ext_id, acl_state, acl_checked_at, mtime FROM kdocs"
                " WHERE source=? AND ns=? ORDER BY path",
                (source, ns),
            ).fetchall()
        ]

    def count(self, source: str, ns: str | None = None) -> int:
        if ns is None:
            row = self._c.execute("SELECT COUNT(*) AS n FROM kdocs WHERE source=?", (source,))
        else:
            row = self._c.execute(
                "SELECT COUNT(*) AS n FROM kdocs WHERE source=? AND ns=?", (source, ns)
            )
        return int(row.fetchone()["n"])

    def count_unresolved(self, ns: str) -> int:
        row = self._c.execute(
            "SELECT COUNT(*) AS n FROM kdocs WHERE source='sp' AND ns=? AND acl_state!='ok'", (ns,)
        ).fetchone()
        return int(row["n"])

    @staticmethod
    def _authz(access: Access, params: list[Any]) -> str:
        """Authorization clause (alias `d` = kdocs). No grants = `0`."""
        parts: list[str] = []
        if access.kb_all:
            parts.append("d.source='kb'")
        elif access.kb_spaces:
            spaces = sorted(access.kb_spaces)
            parts.append(
                "(d.source='kb' AND d.ns IN (" + ",".join("?" for _ in spaces) + "))"
            )
            params.extend(spaces)
        if access.identities:
            ids = sorted(access.identities)
            fresh = " AND d.acl_checked_at >= ?" if access.sp_fresh_after else ""
            parts.append(
                "(d.source='sp' AND d.acl_state='ok'" + fresh + " AND EXISTS ("
                "SELECT 1 FROM kacl a WHERE a.doc_id=d.id AND a.identity IN ("
                + ",".join("?" for _ in ids)
                + ")))"
            )
            if access.sp_fresh_after:
                params.append(access.sp_fresh_after)
            params.extend(ids)
        return "(" + " OR ".join(parts) + ")" if parts else "0"

    def readable(self, doc: dict[str, Any], access: Access) -> bool:
        """Same rule as the query, for direct reads (kb_read/GET)."""
        params: list[Any] = [doc["id"]]
        clause = self._authz(access, params)
        row = self._c.execute(
            f"SELECT 1 FROM kdocs d WHERE d.id=? AND {clause}", tuple(params)
        ).fetchone()
        return row is not None

    def _ranked(self, match: str, access: Access, limit: int) -> list[dict[str, Any]]:
        params: list[Any] = [match]
        clause = self._authz(access, params)
        params.append(limit)
        try:
            rows = self._c.execute(
                "SELECT d.id AS doc_id, d.source, d.ns, d.path, d.title, d.url,"
                " snippet(kfts, 0, '[', ']', '…', 28) AS snippet, bm25(kfts, 1.0, 4.0) AS score"
                " FROM kfts JOIN kchunks c ON c.id = kfts.rowid"
                " JOIN kdocs d ON d.id = c.doc_id"
                f" WHERE kfts MATCH ? AND {clause} ORDER BY score LIMIT ?",
                tuple(params),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [dict(r) for r in rows]

    def search(self, query: str, access: Access, limit: int = 8) -> list[dict[str, Any]]:
        """Lexical hybrid search, already authorized. Three lists (BM25) fused
        by RRF: AND terms (precision), OR terms with prefix
        (coverage) and title/path match (boost)."""
        toks = _tokens(query)
        if not toks or access.empty:
            return []
        quoted = [f'"{t}"' for t in toks]
        lists = [
            self._ranked(" AND ".join(quoted), access, 40),
            self._ranked(" OR ".join(f'"{t}"*' for t in toks), access, 40),
            self._ranked("title:(" + " OR ".join(quoted) + ")", access, 40),
        ]
        fused: dict[int, dict[str, Any]] = {}
        for ranked in lists:
            seen: set[int] = set()
            rank = 0
            for hit in ranked:
                if hit["doc_id"] in seen:
                    continue  # best chunk per document in each list
                seen.add(hit["doc_id"])
                rank += 1
                slot = fused.setdefault(hit["doc_id"], {**hit, "rrf": 0.0})
                slot["rrf"] += 1.0 / (60 + rank)
        out = sorted(fused.values(), key=lambda h: -h["rrf"])[:limit]
        for h in out:
            h["uri"] = make_uri(h["source"], h["ns"], h["path"])
            h["score"] = round(h.pop("rrf"), 5)
        return out

    def list_visible(self, access: Access, source: str, ns: str | None = None) -> list[dict[str, Any]]:
        params: list[Any] = [source]
        clause = self._authz(access, params)
        sql = (
            "SELECT d.source, d.ns, d.path, d.title, d.url, d.mtime FROM kdocs d"
            f" WHERE d.source=? AND {clause}"
        )
        if ns is not None:
            sql += " AND d.ns=?"
            params.append(ns)
        sql += " ORDER BY d.ns, d.path"
        rows = self._c.execute(sql, tuple(params)).fetchall()
        out = [dict(r) for r in rows]
        for r in out:
            r["uri"] = make_uri(r["source"], r["ns"], r["path"])
        return out


def make_uri(source: str, ns: str, path: str) -> str:
    return f"kb://{SP_NS}/{ns}/{path}" if source == "sp" else f"kb://{ns}/{path}"


def parse_uri(uri: str) -> tuple[str, str, str]:
    """`kb://…` → (source, ns, path). Raises KbError on a malformed URI."""
    if not uri.startswith("kb://"):
        raise KbError("uri must start with kb://", 400, code="kb_uri_scheme")
    rest = uri[5:].split("#", 1)[0].strip("/")
    parts = rest.split("/")
    if parts and parts[0] == SP_NS:
        if len(parts) < 3:
            raise KbError("invalid uri", 400, code="kb_uri_invalid")
        return "sp", parts[1], "/".join(parts[2:])
    if len(parts) < 2:
        raise KbError("invalid uri", 400, code="kb_uri_invalid")
    return "kb", parts[0], "/".join(parts[1:])


def clean_doc_path(path: str) -> str:
    path = path.strip()
    if path.startswith("/"):
        raise KbError("path must be relative to the space", 400, code="kb_path_not_relative")
    path = path.rstrip("/")
    if not path or "\x00" in path or "\\" in path:
        raise KbError("invalid path", 400, code="kb_path_invalid")
    segs = path.split("/")
    if len(segs) > _MAX_DEPTH or any(s in ("", ".", "..") or len(s) > 100 for s in segs):
        raise KbError("invalid path", 400, code="kb_path_invalid")
    if not segs[-1].lower().endswith(".md"):
        raise KbError("KB documents must end in .md", 400, code="kb_doc_not_md")
    return "/".join(segs)


def clean_space(name: str) -> str:
    name = name.strip().lower()
    if not _SPACE_RE.match(name) or name == SP_NS:
        raise KbError(
            "invalid space name (a-z, 0-9, _ and -; 'sp' is reserved)", 400, code="kb_space_name_invalid"
        )
    return name


def title_of(path: str, body: str) -> str:
    m = re.search(r"^#\s+(.+?)\s*$", body, re.MULTILINE)
    if m:
        return m.group(1)[:200]
    return Path(path).stem.replace("-", " ").replace("_", " ")[:200]


class KnowledgeBase:
    """/kb namespace — files + index + authorization."""

    def __init__(
        self, root: Path, index: KnowledgeIndex, estore: EnterpriseStore, max_doc_kb: int = 512
    ) -> None:
        self.root = root
        self.index = index
        self.estore = estore
        self.max_doc_bytes = max_doc_kb * 1024
        root.mkdir(parents=True, exist_ok=True)

    # authorization -----------------------------------------------------------
    def access_for(self, user: dict[str, Any] | None, sp_max_age_hours: int = 0) -> Access:
        if not user or user.get("status") != "active":
            return Access()
        kb_all = user.get("role") in ("master", "kb-editor")
        subjects = ["*"]
        if user.get("plan_id"):
            subjects.append(str(user["plan_id"]))
        spaces = frozenset(self.estore.kb_spaces_for_subjects(subjects))
        identities: set[str] = set()
        ident = self.estore.get_identity(str(user["id"]))
        if ident and ident["directory_state"] == "active":
            identities.update(identities_of(ident))
        fresh = ""
        if sp_max_age_hours > 0:
            fresh = (
                _dt.datetime.now(_dt.UTC) - _dt.timedelta(hours=sp_max_age_hours)
            ).isoformat()
        return Access(
            kb_all=kb_all, kb_spaces=spaces, identities=frozenset(identities), sp_fresh_after=fresh
        )

    @staticmethod
    def can_write(user: dict[str, Any] | None) -> bool:
        return bool(
            user and user.get("status") == "active" and user.get("role") in ("master", "kb-editor")
        )

    # files ----------------------------------------------------------------
    def _space_dir(self, space: str) -> Path:
        return self.root / clean_space(space)

    def _doc_file(self, space: str, path: str) -> Path:
        base = self._space_dir(space).resolve()
        target = (base / clean_doc_path(path)).resolve()
        if base not in target.parents:  # realpath inside the space (inv. no. 9)
            raise KbError("path outside the space", 400, code="kb_path_outside")
        return target

    def doc_exists(self, space: str, path: str) -> bool:
        try:
            return self._doc_file(space, path).is_file()
        except KbError:
            return False

    def spaces(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and _SPACE_RE.match(p.name))

    def create_space(self, name: str) -> str:
        name = clean_space(name)
        (self.root / name).mkdir(parents=True, exist_ok=True)
        return name

    def delete_space(self, name: str) -> None:
        import shutil

        name = clean_space(name)
        shutil.rmtree(self.root / name, ignore_errors=True)
        self.index.delete_ns("kb", name)
        self.estore.kb_delete_space_grants(name)

    def put_doc(self, space: str, path: str, content: str) -> dict[str, Any]:
        data = content.encode("utf-8")
        if len(data) > self.max_doc_bytes:
            raise KbError(
                f"document exceeds the {self.max_doc_bytes // 1024} KB limit",
                413,
                code="kb_doc_too_large",
                params={"kb": self.max_doc_bytes // 1024},
            )
        if not (self.root / clean_space(space)).is_dir():
            raise KbError("knowledge space not found", 404, code="kb_space_not_found")
        target = self._doc_file(space, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return self._index_file(clean_space(space), target)

    def delete_doc(self, space: str, path: str) -> bool:
        target = self._doc_file(space, path)
        existed = target.is_file()
        if existed:
            target.unlink()
        self.index.delete_doc("kb", clean_space(space), clean_doc_path(path))
        return existed

    def _index_file(self, space: str, file: Path) -> dict[str, Any]:
        rel = file.resolve().relative_to((self.root / space).resolve()).as_posix()
        body = file.read_text(encoding="utf-8", errors="replace")
        self.index.upsert_doc(
            "kb", space, rel, title_of(rel, body), body, mtime=str(file.stat().st_mtime_ns)
        )
        return {"uri": make_uri("kb", space, rel), "space": space, "path": rel}

    def reindex_all(self) -> dict[str, int]:
        """Boot/manual: the disk is the truth — adds/updates/removes."""
        seen: set[tuple[str, str]] = set()
        n = 0
        for space in self.spaces():
            base = self.root / space
            for file in base.rglob("*.md"):
                if not file.is_file() or file.is_symlink():
                    continue
                rel = file.relative_to(base).as_posix()
                seen.add((space, rel))
                row = self.index.find("kb", space, rel)
                if row and row["mtime"] == str(file.stat().st_mtime_ns):
                    continue
                with contextlib.suppress(KbError):
                    self._index_file(space, file)
                    n += 1
        removed = 0
        for space in self.spaces():
            for d in self.index.docs_for_ns("kb", space):
                if (space, d["path"]) not in seen:
                    self.index.delete_doc_id(int(d["id"]))
                    removed += 1
        return {"indexed": n, "removed": removed}

    # authorized read --------------------------------------------------------
    def read(self, uri: str, access: Access) -> dict[str, Any]:
        source, ns, path = parse_uri(uri)
        doc = self.index.find(source, ns, path)
        # identical 404 for "doesn't exist" and "no permission": doesn't leak existence
        if doc is None or not self.index.readable(doc, access):
            raise KbError("document not found", 404, code="kb_doc_not_found")
        return {
            "uri": make_uri(source, ns, path),
            "title": doc["title"],
            "content": doc["body"],
            "url": doc["url"],
            "source": source,
            "space": ns,
            "path": path,
        }

    def search(self, query: str, access: Access, limit: int = 8) -> list[dict[str, Any]]:
        limit = max(1, min(25, limit))
        hits = self.index.search(query, access, limit)
        return [
            {
                "uri": h["uri"],
                "title": h["title"],
                "snippet": h["snippet"],
                "score": h["score"],
                "source": h["source"],
                "url": h["url"],
            }
            for h in hits
        ]

    def tree(self, access: Access) -> list[dict[str, Any]]:
        """Spaces the user can see, with their documents."""
        visible = self.index.list_visible(access, "kb")
        by_space: dict[str, list[dict[str, Any]]] = {}
        for d in visible:
            by_space.setdefault(d["ns"], []).append(
                {"path": d["path"], "title": d["title"], "uri": d["uri"]}
            )
        spaces: list[str]
        if access.kb_all:
            spaces = self.spaces()
        else:
            spaces = sorted(access.kb_spaces & set(self.spaces()))
        return [{"space": s, "docs": by_space.get(s, [])} for s in spaces]


def identities_of(ident: dict[str, Any]) -> set[str]:
    """Set of a user's Entra identities (ACL keys)."""
    out: set[str] = set()
    if ident.get("oid"):
        out.add(f"oid:{str(ident['oid']).lower()}")
    for key in ("upn", "email"):
        if ident.get(key):
            out.add(f"upn:{str(ident[key]).lower()}")
    for g in ident.get("groups", []):
        out.add(f"grp:{str(g).lower()}")
    return out

