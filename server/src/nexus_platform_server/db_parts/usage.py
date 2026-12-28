# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Usage events and quota state."""

from __future__ import annotations

import contextvars
from typing import Any

from ._base import StoreBase, now_iso as _now_iso



# Strategy label of the turn in progress (phase 5): the QuotaEngine writes the
# usage row without knowing about strategies (quota.py is out of scope for this uplift),
# so the LLM proxy publishes the label HERE around the reconcile and
# insert_usage adopts it when the parameter is not given. ContextVar is task-local
# in asyncio — concurrent requests do not cross; the explicit parameter
# always wins over the ambient value.
USAGE_STRATEGY: contextvars.ContextVar[str] = contextvars.ContextVar(
    "usage_strategy", default=""
)
# Same mechanism for the EFFECTIVE (upstream_model, provider_id) — published
# by the proxy in the reconcile; ("", "") outside the proxy (embedding, tests).
USAGE_UPSTREAM: contextvars.ContextVar[tuple[str, str]] = contextvars.ContextVar(
    "usage_upstream", default=("", "")
)
# Worker chat session (X-Nexus-Session-Id header) — published by the proxy
# in the reconcile; "" outside the proxy ⇒ session_id NULL (embedding, tests).
USAGE_SESSION: contextvars.ContextVar[str] = contextvars.ContextVar(
    "usage_session", default=""
)


class UsageMixin(StoreBase):
    # --- usage -------------------------------------------------------------
    def insert_usage(
        self,
        user_id: str,
        kind: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        session_id: str | None = None,
        call_ref: str | None = None,
        ts: str | None = None,
        strategy: str | None = None,
        upstream_model: str | None = None,
        provider_id: str | None = None,
        cached_input_tokens: int = 0,
    ) -> None:
        if session_id is None:
            session_id = USAGE_SESSION.get() or None
        if strategy is None:
            strategy = USAGE_STRATEGY.get()  # label published by the LLM proxy
        ambient_upstream, ambient_provider = USAGE_UPSTREAM.get()
        if upstream_model is None:
            upstream_model = ambient_upstream
        if provider_id is None:
            provider_id = ambient_provider
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO usage_events(user_id, ts, kind, model, input_tokens,"
                " output_tokens, cost_usd, session_id, call_ref, strategy,"
                " upstream_model, provider_id, cached_input_tokens)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    user_id,
                    ts or _now_iso(),
                    kind,
                    model,
                    input_tokens,
                    output_tokens,
                    cost_usd,
                    session_id,
                    call_ref,
                    strategy,
                    upstream_model,
                    provider_id,
                    cached_input_tokens,
                ),
            )
            self._conn.commit()

    def sum_usage(self, user_id: str, start_iso: str, end_iso: str) -> float:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) AS total FROM usage_events"
            " WHERE user_id = ? AND ts >= ? AND ts <= ?",  # fim inclusivo: gasto
            (user_id, start_iso, end_iso),  # reconciliado no mesmo instante conta
        ).fetchone()
        return float(row["total"])

    def usage_summary(
        self,
        user_id: str | None = None,
        limit: int = 200,
        start_iso: str | None = None,
        end_iso: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate per user; start/end (ISO) trim the window — the admin
        UI uses the current month in the user dialog."""
        where: list[str] = []
        args: list[Any] = []
        if user_id:
            where.append("user_id = ?")
            args.append(user_id)
        if start_iso:
            where.append("ts >= ?")
            args.append(start_iso)
        if end_iso:
            where.append("ts <= ?")
            args.append(end_iso)
        sql = (
            "SELECT user_id, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens,"
            " SUM(output_tokens) AS output_tokens,"
            " SUM(cached_input_tokens) AS cached_input_tokens, SUM(cost_usd) AS cost_usd"
            " FROM usage_events"
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = self._conn.execute(sql + " GROUP BY user_id", args).fetchall()
        return {"rows": [dict(r) for r in rows][:limit]}

    def session_usage(self, user_id: str | None = None) -> dict[str, dict[str, Any]]:
        """Aggregate PER SESSION (GROUP BY session_id) — basis of the session
        overview merge: tokens in+out, cost, number of calls and last
        ts per session_id. Events without session_id (embedding, quota
        reconcile) create no row. Optional per-user filter."""
        sql = (
            "SELECT session_id,"
            " COALESCE(SUM(input_tokens + output_tokens), 0) AS tokens,"
            " COALESCE(SUM(cost_usd), 0) AS cost_usd,"
            " COUNT(*) AS calls,"
            " MAX(ts) AS last_ts"
            " FROM usage_events WHERE session_id IS NOT NULL"
        )
        args: list[Any] = []
        if user_id:
            sql += " AND user_id = ?"
            args.append(user_id)
        rows = self._conn.execute(sql + " GROUP BY session_id", args).fetchall()
        return {str(r["session_id"]): dict(r) for r in rows}

    def usage_by_model_strategy(self, user_id: str | None = None) -> dict[str, Any]:
        """Aggregate PER MODEL × STRATEGY (phase 5) — basis of the
        /admin/usage/models report. strategy '' = direct model choice;
        'automatic' = complexity router; otherwise the explicit strategy
        (economy/balanced/performance/local) that resolved the request."""
        sql = (
            "SELECT model, strategy, COUNT(*) AS calls,"
            " COALESCE(SUM(input_tokens), 0) AS input_tokens,"
            " COALESCE(SUM(output_tokens), 0) AS output_tokens,"
            " COALESCE(SUM(cached_input_tokens), 0) AS cached_input_tokens,"
            " COALESCE(SUM(cost_usd), 0) AS cost_usd"
            " FROM usage_events"
        )
        args: list[Any] = []
        if user_id:
            sql += " WHERE user_id = ?"
            args.append(user_id)
        sql += " GROUP BY model, strategy ORDER BY calls DESC"
        rows = self._conn.execute(sql, args).fetchall()
        return {"rows": [dict(r) for r in rows]}

    # --- quota state ---------------------------------------------------------
    def get_quota_state(self, user_id: str, period_key: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM quota_state WHERE user_id = ? AND period_key = ?",
            (user_id, period_key),
        ).fetchone()
        return dict(row) if row else None

    def put_quota_state(self, state: dict[str, Any]) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO quota_state(user_id, period_key, allowance_usd, consumed_usd,"
                " reserved_usd, gates_json, resets_used, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(user_id, period_key) DO UPDATE SET"
                " allowance_usd=excluded.allowance_usd, consumed_usd=excluded.consumed_usd,"
                " reserved_usd=excluded.reserved_usd, gates_json=excluded.gates_json,"
                " resets_used=excluded.resets_used, updated_at=excluded.updated_at",
                (
                    state["user_id"],
                    state["period_key"],
                    state["allowance_usd"],
                    state["consumed_usd"],
                    state["reserved_usd"],
                    state["gates_json"],
                    state["resets_used"],
                    _now_iso(),
                ),
            )
            self._conn.commit()

    def insert_quota_reset(
        self, user_id: str, period_key: str, released_usd: float, source: str, actor: str
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO quota_resets(user_id, period_key, ts, released_usd, source, actor)"
                " VALUES(?,?,?,?,?,?)",
                (user_id, period_key, _now_iso(), released_usd, source, actor),
            )
            self._conn.commit()

    def list_quota_resets(self, user_id: str, period_key: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM quota_resets WHERE user_id = ? AND period_key = ? ORDER BY ts",
            (user_id, period_key),
        ).fetchall()
        return [dict(r) for r in rows]
