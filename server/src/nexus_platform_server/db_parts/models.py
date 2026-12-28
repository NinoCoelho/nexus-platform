# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""LLM model catalog (DB-backed)."""

from __future__ import annotations

import json
from typing import Any

from ..model_caps import load_levels, load_quality
from ._base import StoreBase, now_iso as _now_iso


class ModelsMixin(StoreBase):
    # --- models + router (LLM catalog in the DB) -----------------------------
    #
    # DB × platform.toml policy (see llm_proxy.resolve_model): empty table
    # ⇒ the proxy mirrors the toml; populated ⇒ the DB is the source of truth. The
    # boot seed (routes_models.seed_models_from_config) fills it from the
    # toml, so in production the DB is born populated.
    #
    # "Single default": upsert with is_default=1 promotes and unmarks the others
    # (same transaction, under write_lock). `auto` is a reserved router name —
    # validation lives in the routes layer.

    def upsert_model(
        self,
        name: str,
        base_url: str,
        api_key_env: str,
        upstream_model: str,
        input_price: float,
        output_price: float,
        is_default: bool,
        enabled: bool,
        provider_id: str | None = None,
        context_window: int | None = None,
        vision: bool = False,
        reasoning_levels: list[str] | None = None,
        quality: dict[str, float] | None = None,
        deployment: str = "",
        routing_enabled: bool = True,
        allow_fallback: bool = True,
        cached_input_price: float | None = None,
    ) -> None:
        with self.write_lock:
            if is_default:
                self._conn.execute("UPDATE models SET is_default = 0 WHERE is_default = 1")
            self._conn.execute(
                "INSERT INTO models(name, base_url, api_key_env, upstream_model,"
                " input_price, output_price, is_default, enabled, updated_at, provider_id,"
                " context_window, vision, reasoning_levels, quality, deployment,"
                " routing_enabled, allow_fallback, cached_input_price)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET"
                " base_url=excluded.base_url, api_key_env=excluded.api_key_env,"
                " upstream_model=excluded.upstream_model, input_price=excluded.input_price,"
                " output_price=excluded.output_price, is_default=excluded.is_default,"
                " enabled=excluded.enabled, updated_at=excluded.updated_at,"
                " provider_id=excluded.provider_id,"
                " context_window=excluded.context_window, vision=excluded.vision,"
                " reasoning_levels=excluded.reasoning_levels, quality=excluded.quality,"
                " deployment=excluded.deployment,"
                " routing_enabled=excluded.routing_enabled,"
                " allow_fallback=excluded.allow_fallback,"
                " cached_input_price=excluded.cached_input_price",
                (
                    name,
                    base_url,
                    api_key_env,
                    upstream_model,
                    float(input_price),
                    float(output_price),
                    1 if is_default else 0,
                    1 if enabled else 0,
                    _now_iso(),
                    provider_id,
                    int(context_window) if context_window else None,
                    1 if vision else 0,
                    json.dumps(list(reasoning_levels or [])),
                    json.dumps(dict(quality or {})),
                    deployment or "",
                    1 if routing_enabled else 0,
                    1 if allow_fallback else 0,
                    float(cached_input_price) if cached_input_price is not None else None,
                ),
            )
            self._conn.commit()

    def set_model_role_default(self, name: str, role: str, on: bool) -> bool:
        """Marks/unmarks `name` as the default model of role `plan` or `execute`.

        Unique per role (marking promotes and unmarks the previous one, in the same transaction). Stays OUTSIDE
        `upsert_model` on purpose: upsert rewrites the whole row and any edit
        would reset the role. Returns False if the model does not exist."""
        if role not in ("plan", "execute"):
            raise ValueError(f"papel desconhecido: {role}")
        col = f"default_{role}"
        with self.write_lock:
            if self._conn.execute("SELECT 1 FROM models WHERE name = ?", (name,)).fetchone() is None:
                return False
            if on:
                self._conn.execute(f"UPDATE models SET {col} = 0 WHERE {col} = 1")
            self._conn.execute(f"UPDATE models SET {col} = ? WHERE name = ?", (1 if on else 0, name))
            self._conn.commit()
        return True

    def set_model_tools_ok(self, name: str, ok: bool | None) -> None:
        """Result of the last tool test. OUTSIDE `upsert_model`, like the role defaults:
        an edit must not erase it (the route clears it when the upstream changes)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE models SET tools_ok = ? WHERE name = ?",
                (None if ok is None else int(ok), name),
            )
            self._conn.commit()

    def list_models(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM models"
        if enabled_only:
            query += " WHERE enabled = 1"
        rows = self._conn.execute(query + " ORDER BY name").fetchall()
        out = [dict(r) for r in rows]
        for row in out:  # colunas JSON saem parseadas (tolerante a lixo)
            row["reasoning_levels"] = load_levels(row.get("reasoning_levels"))
            row["quality"] = load_quality(row.get("quality"))
        return out

    def delete_model(self, name: str) -> bool:
        """Removes the model and clears orphan references in the same transaction —
        the router never points to a nonexistent model and strategies
        that used it as primary cease to exist (missing); when it
        was only a fallback, the field goes back to NULL without misconfiguring the strategy."""
        with self.write_lock:
            cur = self._conn.execute("DELETE FROM models WHERE name = ?", (name,))
            row = self._conn.execute("SELECT * FROM router_config WHERE id = 1").fetchone()
            if row is not None:
                self._conn.execute(
                    "UPDATE router_config SET"
                    " default_model = CASE WHEN default_model = ? THEN NULL ELSE default_model END,"
                    " fallback_model = CASE WHEN fallback_model = ? THEN NULL"
                    " ELSE fallback_model END,"
                    " complex_model = CASE WHEN complex_model = ? THEN NULL ELSE complex_model END,"
                    " updated_at = ?"
                    " WHERE id = 1",
                    (name, name, name, _now_iso()),
                )
            self._conn.execute("DELETE FROM model_strategies WHERE model = ?", (name,))
            self._conn.execute(
                "UPDATE model_strategies SET fallback = NULL, updated_at = ?"
                " WHERE fallback = ?",
                (_now_iso(), name),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def rename_model(self, old: str, new: str) -> bool:
        """Renames the model (PK change) and CASCADES the references in a
        SINGLE transaction: model_strategies (model and fallback), router_config
        (default/fallback/complex) and the {"models"/"personal_models": [...]} gates of ALL
        groups (flags_json — JSON surgery in the same pattern as
        capabilities.plan_flags/routes_groups: tolerant parse, rewrites only
        the group whose gate contains the old name, preserves the rest of the object).
        usage_events does NOT change: history is a past fact and stays under the
        old name — the per-model report shows both names side by side
        when a rename happened. False = old model nonexistent OR new name
        already taken (the route validates both beforehand — 404/409; here it is belt and
        suspenders: no partial UPDATE)."""
        with self.write_lock:
            if (
                self._conn.execute(
                    "SELECT 1 FROM models WHERE name = ?", (old,)
                ).fetchone() is None
                or self._conn.execute(
                    "SELECT 1 FROM models WHERE name = ?", (new,)
                ).fetchone() is not None
            ):
                return False
            self._conn.execute(
                "UPDATE models SET name = ?, updated_at = ? WHERE name = ?",
                (new, _now_iso(), old),
            )
            self._conn.execute(
                "UPDATE model_strategies SET model = ?, updated_at = ?"
                " WHERE model = ?",
                (new, _now_iso(), old),
            )
            self._conn.execute(
                "UPDATE model_strategies SET fallback = ?, updated_at = ?"
                " WHERE fallback = ?",
                (new, _now_iso(), old),
            )
            self._conn.execute(
                "UPDATE router_config SET"
                " default_model = CASE WHEN default_model = ? THEN ? ELSE default_model END,"
                " fallback_model = CASE WHEN fallback_model = ? THEN ? ELSE fallback_model END,"
                " complex_model = CASE WHEN complex_model = ? THEN ? ELSE complex_model END,"
                " updated_at = ?"
                " WHERE id = 1",
                (old, new, old, new, old, new, _now_iso()),
            )
            for plan in self._conn.execute("SELECT id, flags_json FROM plans").fetchall():
                try:
                    flags = json.loads(str(plan["flags_json"] or "{}"))
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue  # unreadable flags: do not corrupt the rest of the cascade
                if not isinstance(flags, dict):
                    continue
                changed = False
                for key in ("models", "personal_models"):
                    gate = flags.get(key)
                    if isinstance(gate, list) and any(str(m) == old for m in gate):
                        flags[key] = [new if str(m) == old else m for m in gate]
                        changed = True
                if not changed:
                    continue
                self._conn.execute(
                    "UPDATE plans SET flags_json = ? WHERE id = ?",
                    (json.dumps(flags, ensure_ascii=False), plan["id"]),
                )
            self._conn.commit()
            return True
