# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Session affinity and routing audit trail (NAIE)."""

from __future__ import annotations

import time
from typing import Any

from ._base import StoreBase, now_iso as _now_iso


# NAIE phase 4: routing audit-trail retention and writable columns
ROUTING_RETENTION_DAYS = 30
_ROUTING_PRUNE_EVERY_SECS = 3600
_ROUTING_COLUMNS = (
    "ts", "user_id", "session_id", "requested", "route_source", "strategy",
    "domain", "tier", "policy", "reasoning_requested", "reasoning_effective",
    "model", "upstream_model", "provider_id", "fallback_model", "attempts",
    "fallback_used", "candidates_json", "cost_estimate_usd", "cost_actual_usd",
    "latency_ms", "status", "http_status", "shadow_model", "shadow_policy",
    "classifier", "classifier_score", "classifier_tier",
    "classifier_shadow_tier", "classifier_shadow_score", "affinity_reason",
)  # fmt: skip
# the outcome (filled in at the end of the request) is the only updatable subset
_ROUTING_OUTCOME_COLUMNS = (
    "attempts", "fallback_used", "reasoning_effective", "model", "upstream_model",
    "provider_id", "cost_estimate_usd", "cost_actual_usd", "latency_ms",
    "status", "http_status",
)  # fmt: skip


class RoutingMixin(StoreBase):
    # --- session affinity (NAIE 3.1) ------------------------------------
    # Routing state per (user, chat session, normalized request):
    # the gateway reuses the model chosen within the conversation (stability
    # + provider prompt cache). Only the LLM proxy writes here.

    def get_session_routing(
        self, user_id: str, session_id: str, requested_key: str
    ) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM session_routing_state"
            " WHERE user_id = ? AND session_id = ? AND requested_key = ?",
            (user_id, session_id, requested_key),
        ).fetchone()
        return dict(row) if row else None

    def upsert_session_routing(
        self,
        user_id: str,
        session_id: str,
        requested_key: str,
        *,
        selected_model: str,
        fallback_model: str | None = None,
        tier: str = "",
        domain: str = "",
        effective_policy: str = "",
        effective_reasoning: str = "",
        fail_count: int = 0,
        classifier_version: str = "",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO session_routing_state(user_id, session_id, requested_key,"
                " selected_model, fallback_model, tier, domain, effective_policy,"
                " effective_reasoning, fail_count, updated_at, classifier_version)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(user_id, session_id, requested_key) DO UPDATE SET"
                " selected_model=excluded.selected_model,"
                " fallback_model=excluded.fallback_model, tier=excluded.tier,"
                " domain=excluded.domain, effective_policy=excluded.effective_policy,"
                " effective_reasoning=excluded.effective_reasoning,"
                " fail_count=excluded.fail_count, updated_at=excluded.updated_at,"
                " classifier_version=excluded.classifier_version",
                (
                    user_id,
                    session_id,
                    requested_key,
                    selected_model,
                    fallback_model,
                    tier,
                    domain,
                    effective_policy,
                    effective_reasoning,
                    int(fail_count),
                    _now_iso(),
                    classifier_version,
                ),
            )
            self._conn.commit()

    def clear_session_routing(
        self, user_id: str, session_id: str, requested_key: str | None = None
    ) -> int:
        """Deletes the session state (all request keys, or just one).
        Returns how many rows were removed."""
        sql = "DELETE FROM session_routing_state WHERE user_id = ? AND session_id = ?"
        args: tuple[Any, ...] = (user_id, session_id)
        if requested_key is not None:
            sql += " AND requested_key = ?"
            args += (requested_key,)
        with self.write_lock:
            cur = self._conn.execute(sql, args)
            self._conn.commit()
            return cur.rowcount

    # --- routing audit trail (NAIE phase 4) ----------------------------
    # Routing metadata only — never message content nor secrets.

    def insert_routing_decision(self, **fields: Any) -> int:
        """Records a decision and returns the id. Unknown columns = TypeError
        (a typo must not become lost data). Opportunistic prune: at most once
        an hour, on the write path."""
        unknown = set(fields) - set(_ROUTING_COLUMNS)
        if unknown:
            raise TypeError(f"unknown routing_decisions columns: {sorted(unknown)}")
        fields.setdefault("ts", _now_iso())
        cols = list(fields)
        with self.write_lock:
            cur = self._conn.execute(
                f"INSERT INTO routing_decisions({', '.join(cols)})"
                f" VALUES({', '.join('?' for _ in cols)})",
                tuple(fields[c] for c in cols),
            )
            self._conn.commit()
            row_id = int(cur.lastrowid or 0)
            now = time.monotonic()
            if now - self._routing_pruned_at >= _ROUTING_PRUNE_EVERY_SECS:
                self._routing_pruned_at = now
                self.prune_routing_decisions()
        return row_id

    def update_routing_decision_outcome(self, decision_id: int, **fields: Any) -> bool:
        """Completes the outcome of an already-recorded decision (actual cost, status,
        latency…). Only the outcome columns are accepted."""
        unknown = set(fields) - set(_ROUTING_OUTCOME_COLUMNS)
        if unknown:
            raise TypeError(f"not an outcome column: {sorted(unknown)}")
        if not fields:
            return False
        sets = ", ".join(f"{c} = ?" for c in fields)
        with self.write_lock:
            cur = self._conn.execute(
                f"UPDATE routing_decisions SET {sets} WHERE id = ?",
                (*fields.values(), int(decision_id)),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def prune_routing_decisions(self, days: int = ROUTING_RETENTION_DAYS) -> int:
        """Deletes decisions older than `days`. Returns how many were removed."""
        import datetime as _dt

        cutoff = (_dt.datetime.now(_dt.UTC) - _dt.timedelta(days=days)).isoformat()
        with self.write_lock:
            cur = self._conn.execute("DELETE FROM routing_decisions WHERE ts < ?", (cutoff,))
            self._conn.commit()
            return cur.rowcount

    def list_routing_decisions(
        self,
        limit: int = 50,
        before_id: int | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        model: str | None = None,
        source: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Most recent first (id desc), cursor pagination by `before_id`.
        Resolves the user's email (None if the user no longer exists)."""
        where: list[str] = []
        args: list[Any] = []
        for col, val in (
            ("r.id <", before_id),
            ("r.session_id =", session_id),
            ("r.user_id =", user_id),
            ("r.model =", model),
            ("r.route_source =", source),
            ("r.status =", status),
        ):
            if val is not None and val != "":
                where.append(f"{col} ?")
                args.append(val)
        sql = (
            "SELECT r.*, u.email AS user_email FROM routing_decisions r"
            " LEFT JOIN users u ON u.id = r.user_id"
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY r.id DESC LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def routing_summary(self, days: int = 7) -> dict[str, Any]:
        """Aggregates of decisions over the last `days` days."""
        import datetime as _dt

        since = (_dt.datetime.now(_dt.UTC) - _dt.timedelta(days=days)).isoformat()
        c = self._conn
        tot = c.execute(
            "SELECT COUNT(*) AS n, COALESCE(AVG(attempts), 0) AS avg_att,"
            " COALESCE(SUM(fallback_used), 0) AS fb,"
            " COALESCE(SUM(status = 'error'), 0) AS err,"
            " COALESCE(SUM(shadow_model IS NOT NULL), 0) AS cmp,"
            " COALESCE(SUM(shadow_model IS NOT NULL AND shadow_model = model), 0) AS agree,"
            " COALESCE(SUM(classifier_shadow_tier IS NOT NULL), 0) AS ccmp,"
            " COALESCE(SUM(classifier_shadow_tier IS NOT NULL"
            "  AND classifier_shadow_tier = COALESCE(classifier_tier, tier)), 0) AS cagree"
            " FROM routing_decisions WHERE ts >= ?",
            (since,),
        ).fetchone()
        n = int(tot["n"])
        by_model = [
            {
                "model": r["model"],
                "count": int(r["n"]),
                "est_usd": float(r["est"]),
                "actual_usd": float(r["act"]),
            }
            for r in c.execute(
                "SELECT model, COUNT(*) AS n, COALESCE(SUM(cost_estimate_usd), 0) AS est,"
                " COALESCE(SUM(cost_actual_usd), 0) AS act FROM routing_decisions"
                " WHERE ts >= ? GROUP BY model ORDER BY n DESC, model",
                (since,),
            ).fetchall()
        ]

        def _counts(col: str) -> dict[str, int]:
            rows = c.execute(
                f"SELECT {col} AS k, COUNT(*) AS n FROM routing_decisions"
                f" WHERE ts >= ? GROUP BY {col}",
                (since,),
            ).fetchall()
            return {str(r["k"] or "none"): int(r["n"]) for r in rows}

        compared, agree = int(tot["cmp"]), int(tot["agree"])
        c_compared, c_agree = int(tot["ccmp"]), int(tot["cagree"])
        return {
            "total": n,
            "by_model": by_model,
            "by_source": _counts("route_source"),
            "by_policy": _counts("policy"),
            # why affinity reused the model (tool_loop|same_or_lower_tier)
            "by_affinity_reason": {
                k: v
                for k, v in _counts("affinity_reason").items()
                if k != "none"
            },
            "fallback_rate": int(tot["fb"]) / n if n else 0.0,
            "avg_attempts": float(tot["avg_att"]),
            "error_rate": int(tot["err"]) / n if n else 0.0,
            "shadow": {
                "compared": compared,
                "agree": agree,
                "disagree": compared - agree,
            },
            # NAIE 5: ONNX (shadow) tier × served heuristic tier
            "classifier_shadow": {
                "compared": c_compared,
                "agree": c_agree,
                "disagree": c_compared - c_agree,
            },
        }
