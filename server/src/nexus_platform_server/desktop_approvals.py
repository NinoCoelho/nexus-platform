# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Modo ausente — aprovação remota das confirmações do controle de desktop do satélite.

O satélite pede (`confirm_remote`), o dono decide pela web/iOS (`/api/satellite/approvals`)
e o gateway devolve `confirm_decision`. Aqui ficam só a persistência (tabela
`desktop_approvals`) e a sanitização da entrada do satélite, que NÃO é confiável.
Nunca se guarda args nem texto digitado: apenas o `summary` truncado.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from typing import Any

APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_SUMMARY = 4200  # a ação INTEIRA (type vai até 2000 chars): o aprovador nunca vê só um prefixo
MAX_TTL_S = 5 * 60  # expires_at do satélite é limitado a 5 min à frente
RETENTION_DAYS = 7
OUTCOMES = frozenset(
    {"local_approved", "local_denied", "remote_approved", "remote_denied", "expired", "cancelled"}
)

def now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def iso(dt: _dt.datetime) -> str:
    """Formato único (segundos, UTC) — comparável como texto no SQL."""
    return dt.astimezone(_dt.UTC).isoformat(timespec="seconds")


def clamp_expiry(raw: Any, at: _dt.datetime) -> str:
    """expires_at do satélite: inválido ⇒ teto; nunca além de 5 min à frente."""
    ceiling = at + _dt.timedelta(seconds=MAX_TTL_S)
    try:
        value = _dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=_dt.UTC)
    except Exception:
        value = ceiling
    return iso(min(value, ceiling))


def sanitize_request(frame: dict[str, Any], at: _dt.datetime) -> dict[str, Any] | None:
    """Valida/trunca um `confirm_remote`; ``None`` = descartar."""
    aid = frame.get("id")
    tool = frame.get("tool")
    if not isinstance(aid, str) or not APPROVAL_ID_RE.match(aid):
        return None
    if not isinstance(tool, str) or not tool.startswith("desktop_"):
        return None
    bot = frame.get("bot") if isinstance(frame.get("bot"), dict) else {}
    return {
        "id": aid,
        "call_id": str(frame.get("call_id") or "")[:64],
        "tool": tool[:40],
        "summary": str(frame.get("summary") or "")[:MAX_SUMMARY],
        "bot": {"id": str(bot.get("id") or "")[:64], "name": str(bot.get("name") or "")[:60]},
        "app": str(frame.get("app") or "")[:100],
        "destructive": bool(frame.get("destructive")),
        "expires_at": clamp_expiry(frame.get("expires_at"), at),
    }


def insert(store: Any, device_id: str, user_id: str, req: dict[str, Any]) -> bool:
    """Cria a linha pendente; ``False`` se o id já existe (dedupe)."""
    at = now()
    with store.write_lock:
        store._conn.execute(
            "DELETE FROM desktop_approvals WHERE created_at < ?",
            (iso(at - _dt.timedelta(days=RETENTION_DAYS)),),
        )
        cur = store._conn.execute(
            "INSERT OR IGNORE INTO desktop_approvals(id, device_id, user_id, call_id, tool,"
            " summary, bot_json, app, destructive, status, created_at, expires_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?)",
            (
                req["id"], device_id, user_id, req["call_id"], req["tool"], req["summary"],
                json.dumps(req["bot"], ensure_ascii=False), req["app"], int(req["destructive"]),
                iso(at), req["expires_at"],
            ),
        )
        store._conn.commit()
        return cur.rowcount == 1


def close(store: Any, device_id: str, user_id: str, approval_id: str, outcome: str) -> bool:
    """`confirm_remote_done`: fecha a linha se ainda pendente (do próprio device)."""
    with store.write_lock:
        cur = store._conn.execute(
            "UPDATE desktop_approvals SET status = ?, decided_at = ?"
            " WHERE user_id = ? AND device_id = ? AND id = ? AND status = 'pending'",
            (outcome, iso(now()), user_id, device_id, approval_id),
        )
        store._conn.commit()
        return cur.rowcount == 1


def get(store: Any, user_id: str, approval_id: str) -> dict[str, Any] | None:
    row = store._conn.execute(
        "SELECT * FROM desktop_approvals WHERE user_id = ? AND id = ?", (user_id, approval_id)
    ).fetchone()
    return dict(row) if row else None


def expire_stale(store: Any, user_id: str) -> None:
    """Pendente vencida vira `expired` (preguiçoso, a cada listagem/decisão)."""
    with store.write_lock:
        store._conn.execute(
            "UPDATE desktop_approvals SET status = 'expired', decided_at = ?"
            " WHERE user_id = ? AND status = 'pending' AND expires_at <= ?",
            (iso(now()), user_id, iso(now())),
        )
        store._conn.commit()


def list_pending(store: Any, user_id: str) -> list[dict[str, Any]]:
    rows = store._conn.execute(
        "SELECT * FROM desktop_approvals WHERE user_id = ? AND status = 'pending'"
        " ORDER BY created_at", (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_recent(store: Any, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    rows = store._conn.execute(
        "SELECT * FROM desktop_approvals WHERE user_id = ? AND status != 'pending'"
        " ORDER BY COALESCE(decided_at, created_at) DESC LIMIT ?", (user_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def decide(store: Any, user_id: str, approval_id: str, status: str, decided_by: str) -> bool:
    """Transição atômica pending → remote_*: só UMA chamada concorrente vence."""
    stamp = iso(now())
    with store.write_lock:
        cur = store._conn.execute(
            "UPDATE desktop_approvals SET status = ?, decided_by = ?, decided_at = ?"
            " WHERE user_id = ? AND id = ? AND status = 'pending' AND expires_at > ?",
            (status, decided_by, stamp, user_id, approval_id, stamp),
        )
        store._conn.commit()
        return cur.rowcount == 1
