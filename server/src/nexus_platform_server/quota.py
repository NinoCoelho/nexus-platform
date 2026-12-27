# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""QuotaEngine — monthly allowance + weekly gates + resets (brief §7).

Model (owner's decision, 2026-12):
- Monthly allowance per user = plans.quota_monthly_usd (NULL = unlimited).
- Weekly gate: per ISO week (UTC), gate = `gate_weekly_pct`% × current
  allowance — snapshot in quota_state.gates_json at week creation.
- Reset: releases `reset_release_pct`% × base monthly quota; then RECALCULATES the
  gates of the remaining weeks (spread of the remainder; the current week's gate
  never falls below what was already spent). `reset_source='pool'` keeps the total fixed
  (future weeks shrink); `'extra'` adds on top of the monthly.
- The check reserves BEFORE the call and reconciles at the end — two simultaneous
  sessions cannot punch through the quota (invariant #11).
"""

from __future__ import annotations

import datetime as _dt
import json
from typing import Any, NamedTuple

from .db import PlatformStore

_RESERVATION_TTL_SECS = 900  # 15 min — unreconciled reservations expire


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def period_key(now: _dt.datetime) -> str:
    return f"{now.year:04d}-{now.month:02d}"


def week_key(now: _dt.datetime) -> str:
    iso = now.isocalendar()
    return f"{iso[0]:04d}-W{iso[1]:02d}"


def _week_start(now: _dt.datetime) -> _dt.datetime:
    """Monday 00:00 UTC of the ISO week of `now`."""
    monday = now.date() - _dt.timedelta(days=now.weekday())
    return _dt.datetime(monday.year, monday.month, monday.day, tzinfo=_dt.UTC)


def _remaining_week_keys(now: _dt.datetime) -> list[str]:
    """Week keys from the current week to the end of the month (including partial ones)."""
    keys: list[str] = []
    cursor = _week_start(now)
    month_end = _dt.datetime(
        now.year + (1 if now.month == 12 else 0),
        1 if now.month == 12 else now.month + 1,
        1,
        tzinfo=_dt.UTC,
    )
    while cursor < month_end:
        keys.append(week_key(cursor))
        cursor += _dt.timedelta(days=7)
    return keys


class QuotaDecision(NamedTuple):
    allowed: bool
    gate: str | None  # "weekly" | "monthly" | None
    resets_left: int = 0


class QuotaResetDenied(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class QuotaEngine:
    def __init__(self, store: PlatformStore) -> None:
        self._store = store
        self._reservations: dict[str, list[tuple[float, float]]] = {}
        # user_id -> [(monotonic_ts, amount_usd)]

    # --- estado ---------------------------------------------------------
    def ensure_state(
        self, user_id: str, plan: dict[str, Any] | None, now: _dt.datetime | None = None
    ) -> dict[str, Any] | None:
        """Row of the current period; None when the plan is unlimited.

        The monthly cap comes from the user's group (plan) on EVERY call; the
        allowance itself is a period snapshot — moving groups clamps it
        down immediately via store.set_user_group, without migrating consumption."""
        now = now or _now()
        pk = period_key(now)
        if not plan or plan.get("quota_monthly_usd") is None:
            # unlimited applies even with orphan state from a previous period
            return None
        state = self._store.get_quota_state(user_id, pk)
        if state is None:
            allowance = float(plan["quota_monthly_usd"])
            pct = float(plan.get("gate_weekly_pct", 25))
            gates = {wk: allowance * pct / 100.0 for wk in _remaining_week_keys(now)}
            state = {
                "user_id": user_id,
                "period_key": pk,
                "allowance_usd": allowance,
                "consumed_usd": 0.0,
                "reserved_usd": 0.0,
                "gates_json": json.dumps(gates),
                "resets_used": 0,
            }
            self._store.put_quota_state(state)
        return state

    def _gates(
        self, state: dict[str, Any], plan: dict[str, Any] | None, now: _dt.datetime
    ) -> dict[str, float]:
        gates = json.loads(state["gates_json"])
        if not plan or plan.get("quota_monthly_usd") is None:
            return gates
        pct = float(plan.get("gate_weekly_pct", 25))
        allowance = float(state["allowance_usd"])
        default_gate = allowance * pct / 100.0
        for wk in _remaining_week_keys(now):
            gates.setdefault(wk, default_gate)
        return gates

    # --- check & reserve ---------------------------------------------------
    def check_and_reserve(
        self,
        user_id: str,
        plan: dict[str, Any] | None,
        est_usd: float,
        now: _dt.datetime | None = None,
    ) -> QuotaDecision:
        now = now or _now()
        with self._store.write_lock:
            self._expire_reservations(user_id)
            state = self.ensure_state(user_id, plan, now)
            if state is None:
                return QuotaDecision(True, None)
            week_spent = self._store.sum_usage(
                user_id, _week_start(now).isoformat(), now.isoformat()
            )
            gates = self._gates(state, plan, now)
            gate = float(gates.get(week_key(now), 0.0))
            reserved = float(state["reserved_usd"])
            resets_left = self._resets_left(state, plan)
            # monthly first: when the weekly gate == allowance (100%), the
            # correct label is "monthly". The allowance is a period snapshot —
            # moving the user to another group clamps it DOWN immediately (see
            # store.set_user_group); headroom only opens in the next period.
            allowance = float(state["allowance_usd"])
            if (
                float(state["consumed_usd"]) + reserved + est_usd
                > allowance + 1e-9
            ):
                return QuotaDecision(False, "monthly", resets_left)
            if week_spent + reserved + est_usd > gate + 1e-9:
                return QuotaDecision(False, "weekly", resets_left)
            state["reserved_usd"] = reserved + est_usd
            self._store.put_quota_state(state)
            self._reservations.setdefault(user_id, []).append(
                (_now().timestamp(), est_usd)
            )
            return QuotaDecision(True, None, resets_left)

    def reconcile(
        self,
        user_id: str,
        est_usd: float,
        actual_usd: float,
        *,
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_input_tokens: int = 0,
        session_id: str | None = None,
        call_ref: str | None = None,
        now: _dt.datetime | None = None,
    ) -> None:
        now = now or _now()
        with self._store.write_lock:
            self._drop_reservation(user_id, est_usd)
            state = self.ensure_state(user_id, self._plan_of(user_id), now)
            if state is not None:
                state["reserved_usd"] = max(0.0, float(state["reserved_usd"]) - est_usd)
                state["consumed_usd"] = float(state["consumed_usd"]) + actual_usd
                self._store.put_quota_state(state)
        self._store.insert_usage(
            user_id,
            "llm",
            model,
            input_tokens,
            output_tokens,
            actual_usd,
            session_id=session_id,
            call_ref=call_ref,
            ts=now.isoformat(),  # engine clock (deterministic for windows)
            cached_input_tokens=cached_input_tokens,
        )

    def release(self, user_id: str, est_usd: float, now: _dt.datetime | None = None) -> None:
        now = now or _now()
        with self._store.write_lock:
            self._drop_reservation(user_id, est_usd)
            state = self.ensure_state(user_id, self._plan_of(user_id), now)
            if state is not None:
                state["reserved_usd"] = max(0.0, float(state["reserved_usd"]) - est_usd)
                self._store.put_quota_state(state)

    def _plan_of(self, user_id: str) -> dict[str, Any] | None:
        user = self._store.get_user(user_id)
        if not user:
            return None
        return self._store.get_plan(user["plan_id"])

    # --- resets --------------------------------------------------------------
    def _resets_left(self, state: dict[str, Any], plan: dict[str, Any] | None) -> int:
        if not plan:
            return 0
        return max(0, int(plan.get("resets_per_month", 0)) - int(state["resets_used"]))

    def reset(self, user_id: str, actor: str, now: _dt.datetime | None = None) -> dict[str, Any]:
        """Applies a reset and recalculates the gates of the remaining weeks."""
        now = now or _now()
        plan = self._plan_of(user_id)
        if not plan or plan.get("quota_monthly_usd") is None:
            raise QuotaResetDenied("no_quota")  # ilimitado — nada a resetar
        with self._store.write_lock:
            state = self.ensure_state(user_id, plan, now)
            assert state is not None
            if actor != "admin":
                if self._resets_left(state, plan) <= 0:
                    raise QuotaResetDenied("resets_exhausted")
            base = float(plan["quota_monthly_usd"])
            released = float(plan.get("reset_release_pct", 20)) * base / 100.0
            source = str(plan.get("reset_source", "pool"))
            allowance = float(state["allowance_usd"])
            if source == "extra":
                allowance += released
            consumed = float(state["consumed_usd"])
            weeks_left = _remaining_week_keys(now)
            remaining = max(0.0, allowance - consumed)
            per_week = remaining / max(1, len(weeks_left))
            week_spent = self._store.sum_usage(
                user_id, _week_start(now).isoformat(), now.isoformat()
            )
            current_wk = week_key(now)
            old_gates = json.loads(state["gates_json"])
            gates = {wk: per_week for wk in weeks_left if wk != current_wk}
            # released is usable IN the current week; the gate is never below what
            # was already spent nor below the previous gate
            gates[current_wk] = max(
                float(old_gates.get(current_wk, 0.0)), week_spent + released, per_week
            )
            state["allowance_usd"] = allowance
            state["gates_json"] = json.dumps(gates)
            if actor != "admin":
                state["resets_used"] = int(state["resets_used"]) + 1
            self._store.put_quota_state(state)
            self._store.insert_quota_reset(user_id, state["period_key"], released, source, actor)
            return {
                "released_usd": released,
                "source": source,
                "allowance_usd": allowance,
                "gates": gates,
                "resets_used": int(state["resets_used"]),
                "resets_left": self._resets_left(state, plan),
            }

    # --- snapshot (UI) --------------------------------------------------------
    def snapshot(
        self, user_id: str, plan: dict[str, Any] | None, now: _dt.datetime | None = None
    ) -> dict[str, Any]:
        now = now or _now()
        state = self.ensure_state(user_id, plan, now)
        if state is None:
            return {
                "unlimited": True,
                "period": period_key(now),
                "week": week_key(now),
            }
        week_spent = self._store.sum_usage(
            user_id, _week_start(now).isoformat(), now.isoformat()
        )
        gates = self._gates(state, plan, now)
        allowance = float(state["allowance_usd"])
        return {
            "unlimited": False,
            "period": state["period_key"],
            "week": week_key(now),
            "allowance_usd": allowance,
            "consumed_usd": float(state["consumed_usd"]),
            "reserved_usd": float(state["reserved_usd"]),
            "week_gate_usd": float(gates.get(week_key(now), 0.0)),
            "week_spent_usd": week_spent,
            "gates": gates,
            "resets_used": int(state["resets_used"]),
            "resets_left": self._resets_left(state, plan),
        }

    # --- in-memory reservations (TTL) --------------------------------------------
    def _expire_reservations(self, user_id: str) -> None:
        entries = self._reservations.get(user_id)
        if not entries:
            return
        cutoff = _now().timestamp() - _RESERVATION_TTL_SECS
        expired = [amt for ts, amt in entries if ts < cutoff]
        kept = [(ts, amt) for ts, amt in entries if ts >= cutoff]
        self._reservations[user_id] = kept
        if not expired:
            return
        state = self._store.get_quota_state(
            user_id, period_key(_now())
        )
        if state:
            state["reserved_usd"] = max(
                0.0, float(state["reserved_usd"]) - sum(expired)
            )
            self._store.put_quota_state(state)

    def _drop_reservation(self, user_id: str, amount: float) -> None:
        entries = self._reservations.get(user_id)
        if not entries:
            return
        for i, (_ts, amt) in enumerate(entries):
            if abs(amt - amount) < 1e-9:
                entries.pop(i)
                break
