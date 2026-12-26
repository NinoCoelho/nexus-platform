# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Router config, providers, model-provider link and strategies."""

from __future__ import annotations

from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class ProvidersMixin(StoreBase):
    def get_router_config(self) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM router_config WHERE id = 1").fetchone()
        return dict(row) if row else None

    def set_router_config(
        self,
        default_model: str | None,
        fallback_model: str | None,
        complex_enabled: bool,
        complex_model: str | None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO router_config(id, default_model, fallback_model,"
                " complex_enabled, complex_model, updated_at)"
                " VALUES(1, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET"
                " default_model=excluded.default_model, fallback_model=excluded.fallback_model,"
                " complex_enabled=excluded.complex_enabled, complex_model=excluded.complex_model,"
                " updated_at=excluded.updated_at",
                (
                    default_model,
                    fallback_model,
                    1 if complex_enabled else 0,
                    complex_model,
                    _now_iso(),
                ),
            )
            self._conn.commit()

    # --- providers (fase 5 + v2.1 §7.5) -----------------------------------------
    #
    # A provider groups base_url + the key auth: `api_key_enc` (ciphertext
    # Fernet of the gateway — SAME mechanism as site credentials; the
    # plaintext never touches the DB nor leaves via the API — listings return only
    # has_key) and `api_key_env` (NAME of the env var, legacy S1, fallback).
    # Auth resolution in llm_proxy: api_key_enc > api_key_env > no
    # Authorization (local provider without a key). `local` marks a private upstream
    # — input to the "local" strategy restriction (never route to cloud).
    # A model with provider_id inherits base_url/auth from the provider AT RESOLUTION
    # (llm_proxy._entry_from_row): a missing/disabled provider leaves the
    # model unresolvable (404).

    def create_provider(
        self,
        provider_id: str,
        name: str,
        base_url: str | None,
        api_key_env: str | None,
        local: bool,
        enabled: bool,
        api_key_enc: str | None = None,
        kind: str = "openai_compat",
        owner_user_id: str | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO providers(id, name, base_url, api_key_env, local,"
                " enabled, updated_at, api_key_enc, kind, owner_user_id)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    provider_id,
                    name,
                    base_url,
                    api_key_env,
                    1 if local else 0,
                    1 if enabled else 0,
                    _now_iso(),
                    api_key_enc,
                    kind,
                    owner_user_id,
                ),
            )
            self._conn.commit()

    def get_provider(self, provider_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM providers WHERE id = ?", (provider_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_provider_by_name(self, name: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM providers WHERE name = ?", (name,)
        ).fetchone()
        return dict(row) if row else None

    def list_providers(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM providers ORDER BY name").fetchall()
        return [dict(r) for r in rows]

    def update_provider(
        self,
        provider_id: str,
        *,
        name: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        local: bool | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        """PATCH parcial — campo None permanece. Retorno None = inexistente."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT * FROM providers WHERE id = ?", (provider_id,)
            ).fetchone()
            if row is None:
                return None
            merged = dict(row)
            if name is not None:
                merged["name"] = name
            if base_url is not None:
                merged["base_url"] = base_url
            if api_key_env is not None:
                merged["api_key_env"] = api_key_env
            if local is not None:
                merged["local"] = 1 if local else 0
            if enabled is not None:
                merged["enabled"] = 1 if enabled else 0
            self._conn.execute(
                "UPDATE providers SET name=?, base_url=?, api_key_env=?, local=?,"
                " enabled=?, updated_at=? WHERE id=?",
                (
                    merged["name"],
                    merged["base_url"],
                    merged["api_key_env"],
                    merged["local"],
                    merged["enabled"],
                    _now_iso(),
                    provider_id,
                ),
            )
            self._conn.commit()
            return merged

    def provider_in_use(self, provider_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM models WHERE provider_id = ? LIMIT 1", (provider_id,)
        ).fetchone()
        return row is not None

    def delete_provider(self, provider_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def set_provider_api_key(self, provider_id: str, enc: str | None) -> bool:
        """Stores (or, with None, REMOVES) the ciphertext of the provider key.
        False = provider nonexistent. The plaintext never passes through here —
        the caller encrypts (security.encrypt_secret) and discards the original."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE providers SET api_key_enc = ?, updated_at = ? WHERE id = ?",
                (enc, _now_iso(), provider_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    # --- models: provider link (v2.1 §7.5) -----------------------------
    #
    # A model is ALWAYS born with a provider (POST/PATCH require provider_id) and
    # the logical name stays stable in usage while upstream_model changes.
    # set_model_provider is the boot-migration piece: re-points legacy rows
    # (provider_id NULL) to providers derived from (base_url, api_key_env).

    def set_model_provider(self, name: str, provider_id: str | None) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE models SET provider_id = ?, updated_at = ? WHERE name = ?",
                (provider_id, _now_iso(), name),
            )
            self._conn.commit()
            return cur.rowcount > 0

    # --- model_strategies (fase 5) ----------------------------------------------
    #
    # One row per explicit strategy (economy/balanced/performance/local);
    # "automatic" stays in router_config (complexity heuristic).

    def set_strategy(self, strategy: str, model: str, fallback: str | None) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO model_strategies(strategy, model, fallback, updated_at)"
                " VALUES(?,?,?,?)"
                " ON CONFLICT(strategy) DO UPDATE SET"
                " model=excluded.model, fallback=excluded.fallback,"
                " updated_at=excluded.updated_at",
                (strategy, model, fallback, _now_iso()),
            )
            self._conn.commit()

    def get_strategy(self, strategy: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM model_strategies WHERE strategy = ?", (strategy,)
        ).fetchone()
        return dict(row) if row else None

    def list_strategies(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM model_strategies").fetchall()
        return [dict(r) for r in rows]
