# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 5 tables (corporate identity + KB), in the SAME platform.db.

Deliberately outside db.py: db.py is shared and this module only
needs the per-thread connection and the write_lock of PlatformStore. The schema is
idempotent (CREATE IF NOT EXISTS) and runs at boot.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import secrets
from typing import Any

from .db import PlatformStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS enterprise_settings(
  key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_identity(
  user_id TEXT PRIMARY KEY, tid TEXT NOT NULL, oid TEXT NOT NULL,
  upn TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
  groups_json TEXT NOT NULL DEFAULT '[]',
  role_managed INTEGER NOT NULL DEFAULT 0,
  directory_state TEXT NOT NULL DEFAULT 'active',
  last_login TEXT, last_sync TEXT, created_at TEXT NOT NULL,
  UNIQUE(tid, oid)
);
CREATE TABLE IF NOT EXISTS entra_group_map(
  entra_group_id TEXT PRIMARY KEY, label TEXT NOT NULL DEFAULT '',
  plan_id TEXT, grant_role TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oidc_states(
  state TEXT PRIMARY KEY, nonce TEXT NOT NULL, verifier TEXT NOT NULL,
  redirect_uri TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oidc_handoff(
  code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, user_agent TEXT,
  expires_at TEXT NOT NULL, used_at TEXT
);
CREATE TABLE IF NOT EXISTS kb_grants(
  space TEXT NOT NULL, subject TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY(space, subject)
);
CREATE TABLE IF NOT EXISTS kb_proposals(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, space TEXT NOT NULL, path TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '', content TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
  decided_by TEXT, decided_at TEXT, note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sync_status(
  source TEXT PRIMARY KEY, running INTEGER NOT NULL DEFAULT 0,
  started_at TEXT, finished_at TEXT, status TEXT NOT NULL DEFAULT 'never',
  error TEXT NOT NULL DEFAULT '', stats_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS m365_tokens(
  user_id TEXT PRIMARY KEY, refresh_token_enc TEXT NOT NULL,
  scopes TEXT NOT NULL DEFAULT '', upn TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS m365_states(
  state TEXT PRIMARY KEY, user_id TEXT NOT NULL, verifier TEXT NOT NULL,
  redirect_uri TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS m365_wants(
  user_id TEXT PRIMARY KEY, wants_json TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS m365_poll(
  user_id TEXT NOT NULL, resource TEXT NOT NULL, cursor_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL, PRIMARY KEY(user_id, resource)
);
CREATE TABLE IF NOT EXISTS google_accounts(
  user_id TEXT NOT NULL, sub TEXT NOT NULL, email TEXT NOT NULL, hd TEXT NOT NULL DEFAULT '',
  refresh_token_enc TEXT NOT NULL DEFAULT '', scopes TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'ok', is_default INTEGER NOT NULL DEFAULT 0,
  connected_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(user_id, sub)
);
CREATE TABLE IF NOT EXISTS google_states(
  state TEXT PRIMARY KEY, user_id TEXT NOT NULL, verifier TEXT NOT NULL, nonce_hash TEXT NOT NULL,
  redirect_uri TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS google_wants(
  user_id TEXT PRIMARY KEY, wants_json TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS google_poll(
  user_id TEXT NOT NULL, sub TEXT NOT NULL, resource TEXT NOT NULL,
  cursor_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL,
  PRIMARY KEY(user_id, sub, resource)
);
CREATE TABLE IF NOT EXISTS sp_drives(
  drive_id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, site TEXT NOT NULL,
  library TEXT NOT NULL, delta_link TEXT NOT NULL DEFAULT '',
  last_sync_at TEXT, docs INTEGER NOT NULL DEFAULT 0
);
"""

STATE_TTL_SECS = 600
HANDOFF_TTL_SECS = 60


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def _iso(dt: _dt.datetime | None = None) -> str:
    return (dt or _now()).isoformat()


def code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _m365_resource(want: dict[str, Any]) -> str:
    """The ``m365_poll`` cursor a declared need uses (the names ``m365_poller`` gives them)."""
    event = str(want.get("event"))
    if event == "file.changed":
        return f"files:{want.get('drive_id') or ''}"
    if event == "teams.message":
        if want.get("chat_id"):
            return f"teams:chat:{want['chat_id']}"
        return f"teams:channel:{want.get('team_id') or ''}:{want.get('channel_id') or ''}"
    if event in ("mail.received", "mail.sent"):  # a shared mailbox has its own feed
        base = "mail" if event == "mail.received" else "mail_sent"
        return f"{base}:{want['mailbox']}" if want.get("mailbox") else base
    return "calendar" if event == "calendar.upcoming" else ""


class EnterpriseStore:
    def __init__(self, store: PlatformStore) -> None:
        self._s = store
        with store.write_lock:
            store._conn.executescript(_SCHEMA)
            cols = {r[1] for r in store._conn.execute("PRAGMA table_info(oidc_states)")}
            if "client" not in cols:  # idempotent migration: which app started the login
                store._conn.execute("ALTER TABLE oidc_states ADD COLUMN client TEXT NOT NULL DEFAULT ''")
            store._conn.commit()

    # helpers ---------------------------------------------------------------
    @property
    def _c(self):
        return self._s._conn

    def _exec(self, sql: str, params: tuple = ()) -> int:
        with self._s.write_lock:
            cur = self._c.execute(sql, params)
            self._c.commit()
            return cur.rowcount

    def _all(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self._c.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        row = self._c.execute(sql, params).fetchone()
        return dict(row) if row else None

    # settings ----------------------------------------------------------------
    def get_setting(self, key: str) -> dict[str, Any]:
        row = self._one("SELECT value_json FROM enterprise_settings WHERE key=?", (key,))
        if not row:
            return {}
        try:
            val = json.loads(row["value_json"])
        except ValueError:
            return {}
        return val if isinstance(val, dict) else {}

    def set_setting(self, key: str, value: dict[str, Any]) -> None:
        self._exec(
            "INSERT INTO enterprise_settings(key,value_json,updated_at) VALUES(?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,"
            " updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), _iso()),
        )

    # m365 (delegated tokens: the blob is already encrypted by the caller) --------
    def m365_put_state(self, state: str, user_id: str, verifier: str, redirect_uri: str) -> None:
        cutoff = _iso(_now() - _dt.timedelta(seconds=STATE_TTL_SECS))
        self._exec("DELETE FROM m365_states WHERE created_at < ?", (cutoff,))
        self._exec(
            "INSERT INTO m365_states(state,user_id,verifier,redirect_uri,created_at) VALUES(?,?,?,?,?)",
            (state, user_id, verifier, redirect_uri, _iso()),
        )

    def m365_pop_state(self, state: str) -> dict[str, Any] | None:
        """Single use (callback anti-replay)."""
        with self._s.write_lock:
            row = self._one("SELECT * FROM m365_states WHERE state=?", (state,))
            if row:
                self._c.execute("DELETE FROM m365_states WHERE state=?", (state,))
                self._c.commit()
        if not row or row["created_at"] < _iso(_now() - _dt.timedelta(seconds=STATE_TTL_SECS)):
            return None
        return row

    def m365_save_token(self, user_id: str, refresh_enc: str, scopes: str, upn: str) -> None:
        self._exec(
            "INSERT INTO m365_tokens(user_id,refresh_token_enc,scopes,upn,updated_at) VALUES(?,?,?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET refresh_token_enc=excluded.refresh_token_enc,"
            " scopes=excluded.scopes, upn=excluded.upn, updated_at=excluded.updated_at",
            (user_id, refresh_enc, scopes, upn, _iso()),
        )

    def m365_rotate_token(self, user_id: str, old_enc: str, new_enc: str) -> None:
        """Compare-and-set: the gateway and the event producer may refresh at once."""
        self._exec("UPDATE m365_tokens SET refresh_token_enc=?, updated_at=? WHERE user_id=? AND refresh_token_enc=?",
                   (new_enc, _iso(), user_id, old_enc))

    def m365_get_token(self, user_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM m365_tokens WHERE user_id=?", (user_id,))

    # workflow-trigger polling (what the user's workflows want + per-resource cursors) -----
    def m365_set_wants(self, user_id: str, wants: list[dict[str, Any]]) -> None:
        if not wants:
            self.m365_clear_polling(user_id)
            return
        self._exec(
            "INSERT INTO m365_wants(user_id,wants_json,updated_at) VALUES(?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET wants_json=excluded.wants_json, updated_at=excluded.updated_at",
            (user_id, json.dumps(wants), _iso()),
        )
        # same for each feed nobody asks for any more: turning a workflow back on never replays
        keep = {_m365_resource(w) for w in wants}
        for r in self._all("SELECT resource FROM m365_poll WHERE user_id=?", (user_id,)):
            if r["resource"] not in keep:
                self._exec("DELETE FROM m365_poll WHERE user_id=? AND resource=?", (user_id, r["resource"]))

    def m365_list_wants(self) -> list[tuple[str, list[dict[str, Any]]]]:
        out: list[tuple[str, list[dict[str, Any]]]] = []
        for r in self._all("SELECT user_id, wants_json FROM m365_wants ORDER BY user_id"):
            try:
                w = json.loads(r["wants_json"])
            except ValueError:
                continue
            if isinstance(w, list) and w:
                out.append((str(r["user_id"]), [x for x in w if isinstance(x, dict)]))
        return out

    def m365_get_cursor(self, user_id: str, resource: str) -> dict[str, Any] | None:
        r = self._one("SELECT cursor_json FROM m365_poll WHERE user_id=? AND resource=?", (user_id, resource))
        if not r:
            return None
        try:
            c = json.loads(r["cursor_json"])
        except ValueError:
            return None
        return c if isinstance(c, dict) else None

    def m365_put_cursor(self, user_id: str, resource: str, cursor: dict[str, Any]) -> None:
        self._exec(
            "INSERT INTO m365_poll(user_id,resource,cursor_json,updated_at) VALUES(?,?,?,?)"
            " ON CONFLICT(user_id,resource) DO UPDATE SET cursor_json=excluded.cursor_json,"
            " updated_at=excluded.updated_at",
            (user_id, resource, json.dumps(cursor), _iso()),
        )

    def m365_clear_polling(self, user_id: str) -> None:
        """No workflow wants anything (or the account stopped being usable): forget the
        cursors too, so a later re-enable starts from "now" instead of replaying old mail."""
        self._exec("DELETE FROM m365_wants WHERE user_id=?", (user_id,))
        self._exec("DELETE FROM m365_poll WHERE user_id=?", (user_id,))

    def m365_drop_dead_token(self, user_id: str, failed_enc: str) -> None:
        """Disconnect only if that token is still the stored one: a late failure of an old
        token never undoes a reconnect or another process's rotation."""
        if self._exec("DELETE FROM m365_tokens WHERE user_id=? AND refresh_token_enc=?", (user_id, failed_enc)) > 0:
            self._exec("DELETE FROM m365_poll WHERE user_id=?", (user_id,))

    def m365_delete_token(self, user_id: str) -> bool:
        # cursors go with the token: after a reconnect the poller restarts from "now"
        self._exec("DELETE FROM m365_poll WHERE user_id=?", (user_id,))
        return self._exec("DELETE FROM m365_tokens WHERE user_id=?", (user_id,)) > 0

    # google (several accounts per user, keyed by Google's stable `sub`; blobs come encrypted) --
    def google_put_state(
        self, state: str, user_id: str, verifier: str, nonce_hash: str, redirect_uri: str
    ) -> None:
        cutoff = _iso(_now() - _dt.timedelta(seconds=STATE_TTL_SECS))
        self._exec("DELETE FROM google_states WHERE created_at < ?", (cutoff,))
        self._exec(
            "INSERT INTO google_states(state,user_id,verifier,nonce_hash,redirect_uri,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (state, user_id, verifier, nonce_hash, redirect_uri, _iso()),
        )

    def google_pop_state(self, state: str) -> dict[str, Any] | None:
        """Single use (callback anti-replay)."""
        with self._s.write_lock:
            row = self._one("SELECT * FROM google_states WHERE state=?", (state,))
            if row:
                self._c.execute("DELETE FROM google_states WHERE state=?", (state,))
                self._c.commit()
        if not row or row["created_at"] < _iso(_now() - _dt.timedelta(seconds=STATE_TTL_SECS)):
            return None
        return row

    def google_accounts(self, user_id: str) -> list[dict[str, Any]]:
        """The default account first, then in the order they were connected."""
        return self._all(
            "SELECT * FROM google_accounts WHERE user_id=? ORDER BY is_default DESC, connected_at, sub",
            (user_id,),
        )

    def google_get_account(self, user_id: str, sub: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM google_accounts WHERE user_id=? AND sub=?", (user_id, sub))

    def google_save_account(
        self, user_id: str, sub: str, *, email: str, hd: str, refresh_enc: str, scopes: str, max_accounts: int
    ) -> bool:
        """Connect or reconnect. False = a NEW account above ``max_accounts`` (nothing saved)."""
        with self._s.write_lock:
            known = self.google_get_account(user_id, sub)
            total = int(self._one("SELECT COUNT(*) AS n FROM google_accounts WHERE user_id=?", (user_id,))["n"])
            if known is None and total >= max_accounts:
                return False
            if known is not None and known["state"] != "ok":
                # a dead connection was not polled: restart from "now" instead of replaying
                self._c.execute("DELETE FROM google_poll WHERE user_id=? AND sub=?", (user_id, sub))
            self._c.execute(
                "INSERT INTO google_accounts(user_id,sub,email,hd,refresh_token_enc,scopes,state,is_default,"
                "connected_at,updated_at) VALUES(?,?,?,?,?,?,'ok',?,?,?)"
                " ON CONFLICT(user_id,sub) DO UPDATE SET email=excluded.email, hd=excluded.hd,"
                " refresh_token_enc=excluded.refresh_token_enc, scopes=excluded.scopes, state='ok',"
                " updated_at=excluded.updated_at",
                (user_id, sub, email, hd, refresh_enc, scopes, 0 if total else 1, _iso(), _iso()),
            )
            self._c.commit()
        return True

    def google_rotate_token(self, user_id: str, sub: str, old_enc: str, new_enc: str) -> None:
        self._exec(
            "UPDATE google_accounts SET refresh_token_enc=?, updated_at=?"
            " WHERE user_id=? AND sub=? AND refresh_token_enc=?",
            (new_enc, _iso(), user_id, sub, old_enc),
        )

    def google_mark_reconnect(self, user_id: str, sub: str, failed_enc: str) -> bool:
        """The grant is dead: blank the token, keep the row so the user sees WHICH account.
        Compare-and-set: a late failure of an old token never undoes a reconnect."""
        return self._exec(
            "UPDATE google_accounts SET state='reconnect', refresh_token_enc='', updated_at=?"
            " WHERE user_id=? AND sub=? AND refresh_token_enc=?",
            (_iso(), user_id, sub, failed_enc),
        ) > 0

    def google_set_default(self, user_id: str, sub: str) -> bool:
        with self._s.write_lock:
            if self.google_get_account(user_id, sub) is None:
                return False
            self._c.execute(
                "UPDATE google_accounts SET is_default=(sub=?) WHERE user_id=?", (sub, user_id))
            self._c.commit()
        return True

    def google_delete_account(self, user_id: str, sub: str) -> bool:
        with self._s.write_lock:
            self._c.execute("DELETE FROM google_poll WHERE user_id=? AND sub=?", (user_id, sub))
            gone = self._c.execute(
                "DELETE FROM google_accounts WHERE user_id=? AND sub=?", (user_id, sub)).rowcount > 0
            rest = self.google_accounts(user_id)
            if rest and not rest[0]["is_default"]:  # the default left: the oldest one takes over
                self._c.execute(
                    "UPDATE google_accounts SET is_default=1 WHERE user_id=? AND sub=?",
                    (user_id, rest[0]["sub"]))
            self._c.commit()
        return gone

    def google_sub_in_use(self, sub: str) -> bool:
        """Does any user of this gateway still hold a live grant for this Google account?"""
        return self._one(
            "SELECT 1 AS x FROM google_accounts WHERE sub=? AND refresh_token_enc<>'' LIMIT 1", (sub,)
        ) is not None

    def google_set_wants(self, user_id: str, wants: list[dict[str, Any]]) -> None:
        if not wants:  # forget the cursors too: a later re-enable starts from "now"
            self._exec("DELETE FROM google_wants WHERE user_id=?", (user_id,))
            self._exec("DELETE FROM google_poll WHERE user_id=?", (user_id,))
            return
        self._exec(
            "INSERT INTO google_wants(user_id,wants_json,updated_at) VALUES(?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET wants_json=excluded.wants_json, updated_at=excluded.updated_at",
            (user_id, json.dumps(wants), _iso()),
        )
        # same for each feed nobody asks for any more: turning a workflow back on never replays
        for row in self.google_accounts(user_id):
            email, keep = str(row["email"]).casefold(), set()
            for w in wants:
                if str(w.get("account") or email).casefold() != email:
                    continue
                kind = str(w.get("event")).split(".")[0]
                keep.add(f"files:{w.get('drive_id')}" if kind == "file" else kind)
            for r in self._all("SELECT resource FROM google_poll WHERE user_id=? AND sub=?", (user_id, row["sub"])):
                if r["resource"] not in keep:
                    self._exec("DELETE FROM google_poll WHERE user_id=? AND sub=? AND resource=?",
                               (user_id, row["sub"], r["resource"]))

    def google_list_wants(self) -> list[tuple[str, list[dict[str, Any]]]]:
        rows = self._all("SELECT user_id, wants_json FROM google_wants ORDER BY user_id")
        return [(str(r["user_id"]), json.loads(r["wants_json"])) for r in rows]

    def google_get_cursor(self, user_id: str, sub: str, resource: str) -> dict[str, Any] | None:
        r = self._one("SELECT cursor_json FROM google_poll WHERE user_id=? AND sub=? AND resource=?",
                      (user_id, sub, resource))
        return json.loads(r["cursor_json"]) if r else None

    def google_put_cursor(self, user_id: str, sub: str, resource: str, cursor: dict[str, Any]) -> None:
        # only while the account exists: a pass that ends after a disconnect must not leave a row
        self._exec(
            "INSERT INTO google_poll(user_id,sub,resource,cursor_json,updated_at)"
            " SELECT user_id,sub,?,?,? FROM google_accounts WHERE user_id=? AND sub=?"
            " ON CONFLICT(user_id,sub,resource) DO UPDATE SET cursor_json=excluded.cursor_json,"
            " updated_at=excluded.updated_at",
            (resource, json.dumps(cursor), _iso(), user_id, sub),
        )

    def google_clear_user(self, user_id: str) -> None:
        for table in ("google_accounts", "google_states", "google_wants", "google_poll"):
            self._exec(f"DELETE FROM {table} WHERE user_id=?", (user_id,))

    # oidc state / handoff ----------------------------------------------------
    def put_state(
        self, state: str, nonce: str, verifier: str, redirect_uri: str, client: str = ""
    ) -> None:
        cutoff = _iso(_now() - _dt.timedelta(seconds=STATE_TTL_SECS))
        self._exec("DELETE FROM oidc_states WHERE created_at < ?", (cutoff,))
        self._exec(
            "INSERT INTO oidc_states(state,nonce,verifier,redirect_uri,created_at,client)"
            " VALUES(?,?,?,?,?,?)",
            (state, nonce, verifier, redirect_uri, _iso(), client),
        )

    def peek_state_client(self, state: str) -> str:
        """Which app started this login ('' = web), without consuming the state."""
        row = self._one("SELECT client FROM oidc_states WHERE state=?", (state,))
        return str(row["client"]) if row else ""

    def pop_state(self, state: str) -> dict[str, Any] | None:
        """Single use: the state disappears once consumed (callback anti-replay)."""
        with self._s.write_lock:
            row = self._one("SELECT * FROM oidc_states WHERE state=?", (state,))
            if row:
                self._c.execute("DELETE FROM oidc_states WHERE state=?", (state,))
                self._c.commit()
        if not row:
            return None
        if row["created_at"] < _iso(_now() - _dt.timedelta(seconds=STATE_TTL_SECS)):
            return None
        return row

    def new_handoff(self, user_id: str, user_agent: str) -> str:
        code = secrets.token_urlsafe(32)
        self._exec(
            "INSERT INTO oidc_handoff(code_hash,user_id,user_agent,expires_at) VALUES(?,?,?,?)",
            (
                code_hash(code),
                user_id,
                user_agent[:200],
                _iso(_now() + _dt.timedelta(seconds=HANDOFF_TTL_SECS)),
            ),
        )
        return code

    def consume_handoff(self, code: str) -> dict[str, Any] | None:
        with self._s.write_lock:
            row = self._one("SELECT * FROM oidc_handoff WHERE code_hash=?", (code_hash(code),))
            if not row or row["used_at"] or row["expires_at"] <= _iso():
                return None
            self._c.execute(
                "UPDATE oidc_handoff SET used_at=? WHERE code_hash=?", (_iso(), row["code_hash"])
            )
            self._c.commit()
        return row

    # identidade Entra ---------------------------------------------------------
    def get_identity(self, user_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM user_identity WHERE user_id=?", (user_id,))
        if row:
            row["groups"] = _loads_list(row.pop("groups_json"))
        return row

    def get_identity_by_oid(self, tid: str, oid: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM user_identity WHERE tid=? AND oid=?", (tid, oid))
        if row:
            row["groups"] = _loads_list(row.pop("groups_json"))
        return row

    def list_identities(self) -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM user_identity")
        for r in rows:
            r["groups"] = _loads_list(r.pop("groups_json"))
        return rows

    def upsert_identity(
        self, user_id: str, tid: str, oid: str, upn: str, email: str,
        groups: list[str], role_managed: bool | None = None,
    ) -> None:
        now = _iso()
        self._exec(
            "INSERT INTO user_identity(user_id,tid,oid,upn,email,groups_json,"
            "role_managed,directory_state,last_login,last_sync,created_at)"
            " VALUES(?,?,?,?,?,?,?, 'active', ?, ?, ?)"
            " ON CONFLICT(user_id) DO UPDATE SET tid=excluded.tid, oid=excluded.oid,"
            " upn=excluded.upn, email=excluded.email, groups_json=excluded.groups_json,"
            " directory_state='active', last_login=excluded.last_login,"
            " last_sync=excluded.last_sync"
            + (", role_managed=excluded.role_managed" if role_managed is not None else ""),
            (user_id, tid, oid, upn, email, json.dumps(sorted(set(groups))),
             1 if role_managed else 0, now, now, now),
        )

    def set_identity_state(self, user_id: str, state: str, groups: list[str] | None = None) -> None:
        if groups is None:
            self._exec(
                "UPDATE user_identity SET directory_state=?, last_sync=? WHERE user_id=?",
                (state, _iso(), user_id),
            )
        else:
            self._exec(
                "UPDATE user_identity SET directory_state=?, groups_json=?, last_sync=?"
                " WHERE user_id=?",
                (state, json.dumps(sorted(set(groups))), _iso(), user_id),
            )

    def set_role_managed(self, user_id: str, managed: bool) -> None:
        self._exec(
            "UPDATE user_identity SET role_managed=? WHERE user_id=?", (1 if managed else 0, user_id)
        )

    # account (users) — one-off writes that db.py does not expose ------------------
    def set_user_role(self, user_id: str, role: str) -> None:
        self._exec("UPDATE users SET role=? WHERE id=?", (role, user_id))

    def set_user_status(self, user_id: str, status: str) -> None:
        self._exec("UPDATE users SET status=? WHERE id=?", (status, user_id))
        if status != "active":
            # a long-lived refresh token must not outlive the account being usable
            self.m365_delete_token(user_id)
            self.m365_clear_polling(user_id)
            self.google_clear_user(user_id)

    # group map -----------------------------------------------------------
    def list_group_map(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM entra_group_map ORDER BY label, entra_group_id")

    def put_group_map(self, entra_group_id: str, label: str, plan_id: str | None, grant_role: str) -> None:
        self._exec(
            "INSERT INTO entra_group_map(entra_group_id,label,plan_id,grant_role,created_at)"
            " VALUES(?,?,?,?,?) ON CONFLICT(entra_group_id) DO UPDATE SET"
            " label=excluded.label, plan_id=excluded.plan_id, grant_role=excluded.grant_role",
            (entra_group_id.lower(), label, plan_id, grant_role, _iso()),
        )

    def delete_group_map(self, entra_group_id: str) -> bool:
        return self._exec(
            "DELETE FROM entra_group_map WHERE entra_group_id=?", (entra_group_id.lower(),)
        ) > 0

    # KB grants ----------------------------------------------------------------
    def kb_set_grants(self, space: str, subjects: list[str]) -> None:
        with self._s.write_lock:
            self._c.execute("DELETE FROM kb_grants WHERE space=?", (space,))
            for subj in sorted(set(subjects)):
                self._c.execute(
                    "INSERT INTO kb_grants(space,subject,created_at) VALUES(?,?,?)",
                    (space, subj, _iso()),
                )
            self._c.commit()

    def kb_grants(self, space: str | None = None) -> dict[str, list[str]]:
        rows = (
            self._all("SELECT space, subject FROM kb_grants WHERE space=?", (space,))
            if space
            else self._all("SELECT space, subject FROM kb_grants")
        )
        out: dict[str, list[str]] = {}
        for r in rows:
            out.setdefault(r["space"], []).append(r["subject"])
        return out

    def kb_spaces_for_subjects(self, subjects: list[str]) -> list[str]:
        if not subjects:
            return []
        marks = ",".join("?" for _ in subjects)
        rows = self._all(
            f"SELECT DISTINCT space FROM kb_grants WHERE subject IN ({marks})", tuple(subjects)
        )
        return sorted(r["space"] for r in rows)

    def kb_delete_space_grants(self, space: str) -> None:
        self._exec("DELETE FROM kb_grants WHERE space=?", (space,))

    # KB proposals (the agent suggests; only master/kb-editor publishes) ------------------
    def kb_proposal_add(
        self, user_id: str, space: str, path: str, title: str, content: str, reason: str
    ) -> dict[str, Any]:
        import uuid

        pid = uuid.uuid4().hex[:12]
        self._exec(
            "INSERT INTO kb_proposals(id,user_id,space,path,title,content,reason,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (pid, user_id, space, path, title, content, reason, _iso()),
        )
        return self.kb_proposal_get(pid) or {}

    def kb_proposal_get(self, pid: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM kb_proposals WHERE id=?", (pid,))

    def kb_proposals(self, status: str = "pending") -> list[dict[str, Any]]:
        return self._all(
            "SELECT p.*, COALESCE(u.email,'') AS user_email FROM kb_proposals p"
            " LEFT JOIN users u ON u.id=p.user_id WHERE p.status=? ORDER BY p.created_at DESC LIMIT 200",
            (status,),
        )

    def kb_proposals_pending_count(self, user_id: str | None = None) -> int:
        row = (
            self._one("SELECT COUNT(*) AS n FROM kb_proposals WHERE status='pending' AND user_id=?", (user_id,))
            if user_id
            else self._one("SELECT COUNT(*) AS n FROM kb_proposals WHERE status='pending'")
        )
        return int((row or {}).get("n", 0))

    def kb_proposal_decide(self, pid: str, status: str, decided_by: str, note: str = "") -> bool:
        """Only decides a still-pending proposal (idempotent against double click)."""
        return (
            self._exec(
                "UPDATE kb_proposals SET status=?, decided_by=?, decided_at=?, note=?"
                " WHERE id=? AND status='pending'",
                (status, decided_by, _iso(), note, pid),
            )
            == 1
        )

    def kb_proposal_revert(self, pid: str) -> None:
        """Undoes the approval reservation when the write failed."""
        self._exec(
            "UPDATE kb_proposals SET status='pending', decided_by=NULL, decided_at=NULL WHERE id=?", (pid,)
        )

    # sync ---------------------------------------------------------------------
    def sync_begin(self, source: str) -> bool:
        """Marks running (atomic). False = a run was already in progress."""
        with self._s.write_lock:
            row = self._one("SELECT running FROM sync_status WHERE source=?", (source,))
            if row and row["running"]:
                return False
            self._c.execute(
                "INSERT INTO sync_status(source,running,started_at,status) VALUES(?,1,?, 'running')"
                " ON CONFLICT(source) DO UPDATE SET running=1, started_at=excluded.started_at,"
                " status='running'",
                (source, _iso()),
            )
            self._c.commit()
        return True

    def sync_end(self, source: str, status: str, error: str = "", stats: dict | None = None) -> None:
        self._exec(
            "UPDATE sync_status SET running=0, finished_at=?, status=?, error=?, stats_json=?"
            " WHERE source=?",
            (_iso(), status, error[:500], json.dumps(stats or {}), source),
        )

    def sync_progress(self, source: str, stats: dict) -> None:
        """Partial counters of a running job, for the status screen."""
        self._exec(
            "UPDATE sync_status SET stats_json=? WHERE source=? AND running=1",
            (json.dumps(stats), source),
        )

    def sync_reset_running(self) -> None:
        """Boot: no job survives the process — clears orphan flags."""
        self._exec("UPDATE sync_status SET running=0, status='interrupted' WHERE running=1")

    def get_sync(self, source: str) -> dict[str, Any]:
        row = self._one("SELECT * FROM sync_status WHERE source=?", (source,)) or {
            "source": source, "running": 0, "status": "never", "error": "",
            "started_at": None, "finished_at": None, "stats_json": "{}",
        }
        try:
            row["stats"] = json.loads(row.pop("stats_json"))
        except ValueError:
            row["stats"] = {}
        row["running"] = bool(row["running"])
        return row

    # SharePoint drives ------------------------------------------------------
    def list_drives(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM sp_drives ORDER BY site, library")

    def get_drive(self, drive_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM sp_drives WHERE drive_id=?", (drive_id,))

    def upsert_drive(self, drive_id: str, slug: str, site: str, library: str) -> dict[str, Any]:
        self._exec(
            "INSERT INTO sp_drives(drive_id,slug,site,library) VALUES(?,?,?,?)"
            " ON CONFLICT(drive_id) DO UPDATE SET site=excluded.site, library=excluded.library",
            (drive_id, slug, site, library),
        )
        row = self.get_drive(drive_id)
        assert row is not None
        return row

    def delete_drive(self, drive_id: str) -> None:
        self._exec("DELETE FROM sp_drives WHERE drive_id=?", (drive_id,))

    def slug_taken(self, slug: str) -> bool:
        return self._one("SELECT 1 AS x FROM sp_drives WHERE slug=?", (slug,)) is not None

    def set_drive_delta(self, drive_id: str, delta_link: str, docs: int) -> None:
        self._exec(
            "UPDATE sp_drives SET delta_link=?, last_sync_at=?, docs=? WHERE drive_id=?",
            (delta_link, _iso(), docs, drive_id),
        )

    def set_drive_cursor(self, drive_id: str, link: str) -> None:
        """Mid-pass checkpoint: the next run resumes from this page."""
        self._exec("UPDATE sp_drives SET delta_link=? WHERE drive_id=?", (link, drive_id))

    def clear_drive_delta(self, drive_id: str) -> None:
        self._exec("UPDATE sp_drives SET delta_link='' WHERE drive_id=?", (drive_id,))


def _loads_list(raw: str) -> list[str]:
    try:
        val = json.loads(raw)
    except ValueError:
        return []
    return [str(v) for v in val] if isinstance(val, list) else []


def kb_tools_wanted(config: Any, store: PlatformStore) -> bool:
    """Does the spawn expose kb_search/kb_read to the worker? Only when there is something to query
    (some KB space or SharePoint enabled) — without content, the tool does not even exist."""
    ent = getattr(config, "enterprise", None)  # test/legacy configs without the section
    if ent is None or not ent.kb.enabled:
        return False
    root = config.data_dir / "kb"
    if root.is_dir() and any(p.is_dir() for p in root.iterdir()):
        return True
    if ent.sharepoint.enabled:
        return True
    try:
        row = store._conn.execute(
            "SELECT 1 FROM enterprise_settings WHERE key='sharepoint'"
        ).fetchone()
    except Exception:
        return False
    return row is not None
