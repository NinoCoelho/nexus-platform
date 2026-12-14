"""QuotaEngine — allowance mensal + gates semanais + resets (brief §7).

Modelo (decisão do owner, 2026-12):
- Allowance mensal por usuário = plans.quota_monthly_usd (NULL = ilimitado).
- Gate semanal: por semana ISO (UTC), gate = `gate_weekly_pct`% × allowance
  vigente — snapshot em quota_state.gates_json na criação da semana.
- Reset: libera `reset_release_pct`% × quota mensal base; depois RECALCULA as
  gates das semanas restantes (spread do restante; gate da semana corrente
  nunca fica abaixo do já gasto). `reset_source='pool'` mantém o total fixo
  (semanas futuras encolhem); `'extra'` soma além do mensal.
- Checagem reserva ANTES da chamada e reconcilia no fim — duas sessões
  simultâneas não furam a quota (invariante nº 11).
"""

from __future__ import annotations

import datetime as _dt
import json
from typing import Any, NamedTuple

from .db import PlatformStore

_RESERVATION_TTL_SECS = 900  # 15 min — reservas não reconciliadas expiram


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def period_key(now: _dt.datetime) -> str:
    return f"{now.year:04d}-{now.month:02d}"


def week_key(now: _dt.datetime) -> str:
    iso = now.isocalendar()
    return f"{iso[0]:04d}-W{iso[1]:02d}"


def _week_start(now: _dt.datetime) -> _dt.datetime:
    """Segunda 00:00 UTC da semana ISO de `now`."""
    monday = now.date() - _dt.timedelta(days=now.weekday())
    return _dt.datetime(monday.year, monday.month, monday.day, tzinfo=_dt.UTC)


def _remaining_week_keys(now: _dt.datetime) -> list[str]:
    """Week keys da semana corrente até o fim do mês (inclusive as parciais)."""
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
        """Row do período corrente; None quando o plano é ilimitado."""
        now = now or _now()
        pk = period_key(now)
        if not plan or plan.get("quota_monthly_usd") is None:
            # ilimitado NEM com state órfão de um limite individual removido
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
    def _effective_plan(
        self, user_id: str, plan: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Grupo ∩ limite individual — o MAIS RESTRITIVO vence no mensal.

        Sem linha em user_limits vale só o grupo; com linha, o efetivo mensal
        é min(plan.quota_monthly_usd, limite). Os demais knobs (gate_weekly_pct,
        resets, flags) continuam vindos do grupo.
        """
        limit = self._store.get_user_limit(user_id)
        if limit is None or plan is None:
            return plan
        effective = dict(plan)
        group_quota = plan.get("quota_monthly_usd")
        effective["quota_monthly_usd"] = (
            min(float(group_quota), limit) if group_quota is not None else limit
        )
        return effective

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
            plan = self._effective_plan(user_id, plan)
            limit = self._store.get_user_limit(user_id)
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
            # mensal primeiro: quando o gate semanal == allowance (100%), o
            # rótulo correto é "monthly". Estado criado antes do limite
            # individual existe: ele é clampeado AQUI (o limite nunca afrouxa,
            # mas também não desfaz o crescimento dado por resets 'extra').
            allowance = float(state["allowance_usd"])
            if limit is not None:
                allowance = min(allowance, limit)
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
            ts=now.isoformat(),  # relógio do engine (determinístico p/ janelas)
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
        return self._effective_plan(user_id, self._store.get_plan(user["plan_id"]))

    # --- resets --------------------------------------------------------------
    def _resets_left(self, state: dict[str, Any], plan: dict[str, Any] | None) -> int:
        if not plan:
            return 0
        return max(0, int(plan.get("resets_per_month", 0)) - int(state["resets_used"]))

    def reset(self, user_id: str, actor: str, now: _dt.datetime | None = None) -> dict[str, Any]:
        """Aplica um reset e recalcula as gates das semanas restantes."""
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
            # released é utilizável NA SEMANA corrente; gate nunca abaixo do
            # já gasto nem abaixo do gate anterior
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
        plan = self._effective_plan(user_id, plan)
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
        limit = self._store.get_user_limit(user_id)
        if limit is not None:
            allowance = min(allowance, limit)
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

    # --- reservas em memória (TTL) --------------------------------------------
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
