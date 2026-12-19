# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""PlatformStore — SQLite do control plane (WAL + um único writer serializado).

SQL portável (migração a Postgres depois sem reescrita — plano §5). Toda
escrita passa por `write_lock`; leituras aproveitam WAL sem lock.
"""

from __future__ import annotations

import contextvars
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .model_caps import load_levels, load_quality

_SCHEMA = """
CREATE TABLE IF NOT EXISTS plans(
  id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  quota_monthly_usd REAL,
  gate_weekly_pct REAL NOT NULL DEFAULT 25,
  resets_per_month INTEGER NOT NULL DEFAULT 0,
  reset_release_pct REAL NOT NULL DEFAULT 20,
  reset_source TEXT NOT NULL DEFAULT 'pool',
  flags_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', plan_id TEXT,
  home_path TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invites(
  token TEXT PRIMARY KEY, email TEXT NOT NULL, plan_id TEXT,
  expires_at TEXT NOT NULL, used_at TEXT, created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_resets(
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires_at TEXT NOT NULL,
  used_at TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT,
  user_agent TEXT
);
CREATE TABLE IF NOT EXISTS devices(
  device_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT, kind TEXT,
  token_hash TEXT NOT NULL, last_seen TEXT, revoked_at TEXT,
  created_at TEXT NOT NULL, expires_at TEXT
);
CREATE TABLE IF NOT EXISTS pairing_codes(
  code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_pairing_user ON pairing_codes(user_id, kind, used_at);
CREATE TABLE IF NOT EXISTS usage_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, ts TEXT NOT NULL,
  kind TEXT NOT NULL, model TEXT, input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0,
  session_id TEXT, call_ref TEXT, strategy TEXT NOT NULL DEFAULT '',
  upstream_model TEXT NOT NULL DEFAULT '', provider_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_usage_user_ts ON usage_events(user_id, ts);
CREATE TABLE IF NOT EXISTS quota_state(
  user_id TEXT NOT NULL, period_key TEXT NOT NULL,
  allowance_usd REAL, consumed_usd REAL NOT NULL DEFAULT 0,
  reserved_usd REAL NOT NULL DEFAULT 0,
  gates_json TEXT NOT NULL DEFAULT '{}',
  resets_used INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
  PRIMARY KEY(user_id, period_key)
);
CREATE TABLE IF NOT EXISTS quota_resets(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
  period_key TEXT NOT NULL, ts TEXT NOT NULL, released_usd REAL NOT NULL,
  source TEXT NOT NULL, actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_ops(
  op_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, device_id TEXT NOT NULL,
  call TEXT NOT NULL, tool TEXT NOT NULL, mutable INTEGER NOT NULL DEFAULT 0,
  parked_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
  result TEXT, origin_session_id TEXT, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pending_device ON pending_ops(device_id, status);
CREATE TABLE IF NOT EXISTS desktop_approvals(
  id TEXT NOT NULL, device_id TEXT NOT NULL, user_id TEXT NOT NULL,
  call_id TEXT NOT NULL DEFAULT '', tool TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
  bot_json TEXT NOT NULL DEFAULT '{}', app TEXT NOT NULL DEFAULT '',
  destructive INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, decided_by TEXT, decided_at TEXT,
  PRIMARY KEY(user_id, id)
);
CREATE INDEX IF NOT EXISTS ix_desktop_approvals_user ON desktop_approvals(user_id, status);
CREATE TABLE IF NOT EXISTS terminal_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, user_id TEXT NOT NULL,
  op_id TEXT NOT NULL, destination TEXT NOT NULL DEFAULT 'server',
  command TEXT NOT NULL, cwd TEXT NOT NULL DEFAULT '', exit_code INTEGER,
  status TEXT NOT NULL, duration_ms INTEGER NOT NULL DEFAULT 0,
  out_bytes INTEGER NOT NULL DEFAULT 0, container TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_terminal_audit_ts ON terminal_audit(ts);
CREATE TABLE IF NOT EXISTS socket_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, user_id TEXT NOT NULL,
  op_id TEXT NOT NULL, host TEXT NOT NULL, port INTEGER NOT NULL,
  protocol TEXT NOT NULL DEFAULT 'tcp', ip TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL, duration_ms INTEGER NOT NULL DEFAULT 0,
  bytes_out INTEGER NOT NULL DEFAULT 0, bytes_in INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_socket_audit_ts ON socket_audit(ts);
CREATE TABLE IF NOT EXISTS site_credentials(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, domain TEXT NOT NULL,
  username TEXT NOT NULL, password_enc TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(user_id, domain)
);
CREATE TABLE IF NOT EXISTS skill_grants(
  user_id TEXT NOT NULL, skill TEXT NOT NULL, granted_at TEXT NOT NULL,
  PRIMARY KEY(user_id, skill)
);
CREATE TABLE IF NOT EXISTS credentials(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  name TEXT NOT NULL, value_enc TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'api-key',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(scope, owner_id, name)
);
CREATE TABLE IF NOT EXISTS credential_grants(
  credential_id TEXT NOT NULL, subject_type TEXT NOT NULL,
  subject_id TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY(credential_id, subject_type, subject_id)
);
CREATE TABLE IF NOT EXISTS skill_overrides(
  user_id TEXT NOT NULL, skill TEXT NOT NULL,
  enabled INTEGER NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY(user_id, skill)
);
CREATE TABLE IF NOT EXISTS group_skills(
  group_id TEXT NOT NULL, skill TEXT NOT NULL,
  enabled INTEGER NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY(group_id, skill)
);
CREATE TABLE IF NOT EXISTS skill_catalog(
  name TEXT PRIMARY KEY, owner_id TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  latest_version INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'published',
  tier TEXT NOT NULL DEFAULT 'community',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skill_catalog_versions(
  name TEXT NOT NULL, version INTEGER NOT NULL, sha256 TEXT NOT NULL,
  requires_keys_json TEXT NOT NULL DEFAULT '[]', scan_report_json TEXT NOT NULL DEFAULT '{}',
  published_at TEXT NOT NULL,
  PRIMARY KEY(name, version)
);
CREATE TABLE IF NOT EXISTS skill_clones(
  user_id TEXT NOT NULL, skill TEXT NOT NULL, origin_name TEXT NOT NULL,
  origin_version INTEGER NOT NULL, cloned_at TEXT NOT NULL,
  PRIMARY KEY(user_id, skill)
);
CREATE TABLE IF NOT EXISTS org_skill_access(
  skill TEXT NOT NULL, group_id TEXT NOT NULL,
  PRIMARY KEY(skill, group_id)
);
CREATE TABLE IF NOT EXISTS skill_catalog_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL,
  action TEXT NOT NULL, name TEXT NOT NULL, version INTEGER, detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS models(
  name TEXT PRIMARY KEY, base_url TEXT, api_key_env TEXT, upstream_model TEXT,
  input_price REAL, output_price REAL, is_default INTEGER, enabled INTEGER,
  updated_at TEXT, provider_id TEXT,
  context_window INTEGER, vision INTEGER NOT NULL DEFAULT 0,
  reasoning_levels TEXT NOT NULL DEFAULT '[]', quality TEXT NOT NULL DEFAULT '{}',
  deployment TEXT NOT NULL DEFAULT '', routing_enabled INTEGER NOT NULL DEFAULT 1,
  allow_fallback INTEGER NOT NULL DEFAULT 1, cached_input_price REAL
);
CREATE TABLE IF NOT EXISTS global_settings(
  key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS published_dashboards(
  slug TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
  access TEXT NOT NULL DEFAULT 'private',
  group_ids_json TEXT NOT NULL DEFAULT '[]', user_ids_json TEXT NOT NULL DEFAULT '[]',
  snapshot_json TEXT NOT NULL DEFAULT '{}', branding_json TEXT,
  version INTEGER NOT NULL DEFAULT 1, updated_at TEXT,
  published INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS router_config(
  id INTEGER PRIMARY KEY CHECK (id=1), default_model TEXT, fallback_model TEXT,
  complex_enabled INTEGER, complex_model TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS providers(
  id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, base_url TEXT,
  api_key_env TEXT, local INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1, updated_at TEXT,
  api_key_enc TEXT
);
CREATE TABLE IF NOT EXISTS session_routing_state(
  user_id TEXT NOT NULL, session_id TEXT NOT NULL, requested_key TEXT NOT NULL,
  selected_model TEXT NOT NULL, fallback_model TEXT,
  tier TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '',
  effective_policy TEXT NOT NULL DEFAULT '',
  effective_reasoning TEXT NOT NULL DEFAULT '',
  fail_count INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
  PRIMARY KEY(user_id, session_id, requested_key)
);
CREATE TABLE IF NOT EXISTS routing_decisions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
  user_id TEXT NOT NULL DEFAULT '', session_id TEXT,
  requested TEXT NOT NULL DEFAULT '', route_source TEXT NOT NULL DEFAULT '',
  strategy TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '',
  tier TEXT NOT NULL DEFAULT '', policy TEXT NOT NULL DEFAULT '',
  reasoning_requested TEXT NOT NULL DEFAULT '',
  reasoning_effective TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '', upstream_model TEXT NOT NULL DEFAULT '',
  provider_id TEXT NOT NULL DEFAULT '', fallback_model TEXT,
  attempts INTEGER NOT NULL DEFAULT 1, fallback_used INTEGER NOT NULL DEFAULT 0,
  candidates_json TEXT, cost_estimate_usd REAL NOT NULL DEFAULT 0,
  cost_actual_usd REAL, latency_ms INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ok', http_status INTEGER,
  shadow_model TEXT, shadow_policy TEXT
);
CREATE INDEX IF NOT EXISTS ix_routing_decisions_ts ON routing_decisions(ts);
CREATE INDEX IF NOT EXISTS ix_routing_decisions_user_ts ON routing_decisions(user_id, ts);
CREATE INDEX IF NOT EXISTS ix_routing_decisions_session ON routing_decisions(session_id);
CREATE TABLE IF NOT EXISTS model_strategies(
  strategy TEXT PRIMARY KEY
    CHECK (strategy IN ('economy','balanced','performance','local')),
  model TEXT, fallback TEXT, updated_at TEXT
);
"""


# NAIE fase 4: retenção do audit trail de roteamento e colunas graváveis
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
# o desfecho (preenchido no fim do pedido) é o único subconjunto atualizável
_ROUTING_OUTCOME_COLUMNS = (
    "attempts", "fallback_used", "reasoning_effective", "model", "upstream_model",
    "provider_id", "cost_estimate_usd", "cost_actual_usd", "latency_ms",
    "status", "http_status",
)  # fmt: skip


def _dt_now_minus_days(days: int) -> str:
    import datetime as _d

    return (_d.datetime.now(_d.UTC) - _d.timedelta(days=days)).isoformat()


def _now_iso() -> str:
    import datetime as _dt

    return _dt.datetime.now(_dt.UTC).isoformat()


# Rótulo de estratégia do turno em curso (fase 5): o QuotaEngine escreve o
# usage sem saber de estratégias (quota.py fora do escopo deste uplift),
# então o proxy LLM publica o rótulo AQUI em volta do reconcile e o
# insert_usage o adota quando o parâmetro não vem. ContextVar é task-local
# no asyncio — pedidos concorrentes não se cruzam; o parâmetro explícito
# sempre vence sobre o valor ambiente.
USAGE_STRATEGY: contextvars.ContextVar[str] = contextvars.ContextVar(
    "usage_strategy", default=""
)
# Mesmo mecanismo para (upstream_model, provider_id) EFETIVOS — publicado
# pelo proxy no reconcile; ("", "") fora do proxy (embedding, testes).
USAGE_UPSTREAM: contextvars.ContextVar[tuple[str, str]] = contextvars.ContextVar(
    "usage_upstream", default=("", "")
)
# Sessão de chat do worker (header X-Nexus-Session-Id) — publicada pelo proxy
# no reconcile; "" fora do proxy ⇒ session_id NULL (embedding, testes).
USAGE_SESSION: contextvars.ContextVar[str] = contextvars.ContextVar(
    "usage_session", default=""
)


class PlatformStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        # Reentrante (engine chama put sob lock) e por thread: FastAPI roda
        # handlers sync no threadpool — uma conexão POR THREAD evita o
        # sqlite3.InterfaceError de conexão compartilhada. WAL + busy_timeout
        # dão leitores paralelos; o RLock mantém a escrita serializada.
        self.write_lock = threading.RLock()
        self._routing_pruned_at = 0.0  # monotonic da última poda do audit trail
        with self.write_lock:
            self._conn.executescript(_SCHEMA)
            # Migrações idempotentes (PRAGMA table_info antes do ALTER —
            # rodar o boot duas vezes sobre o mesmo banco é no-op; bancos
            # criados antes da coluna ganham aqui):
            self._ensure_column("devices", "expires_at", "TEXT")  # §14.1
            self._ensure_column("devices", "client_version", "TEXT")  # versão da extensão pareada
            # Multi-satélite: identidade legível + metadados do hello.
            # Tier B: access token curto + refresh rotativo (só devices que pedem; NULL = token
            # permanente do formato antigo, que continua valendo).
            self._ensure_column("devices", "access_expires_at", "TEXT")
            self._ensure_column("devices", "refresh_hash", "TEXT")
            self._ensure_column("devices", "refresh_expires_at", "TEXT")
            self._ensure_column("devices", "prev_refresh_hash", "TEXT")
            self._ensure_column("devices", "refresh_rotated_at", "TEXT")
            self._ensure_column("devices", "profile", "TEXT")  # interactive|autonomous|observer
            self._ensure_column("pairing_codes", "alias", "TEXT")  # identidade pedida no convite
            self._ensure_column("pairing_codes", "tags_json", "TEXT")
            self._ensure_column("pairing_codes", "make_default", "INTEGER NOT NULL DEFAULT 0")
            # status do convite: quem consumiu (p/ a UI fechar no device NOVO, não em qualquer connected)
            self._ensure_column("pairing_codes", "invite_id", "TEXT")
            self._ensure_column("pairing_codes", "consumed_device", "TEXT")
            self._ensure_column("devices", "alias", "TEXT")
            self._ensure_column("devices", "tags_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column("devices", "is_default", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("devices", "os", "TEXT")
            self._ensure_column("devices", "hostname", "TEXT")
            self._ensure_column("devices", "capabilities_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column("devices", "allowed_roots_json", "TEXT NOT NULL DEFAULT '[]'")
            # sensores locais anunciados pelo satélite (só nome/kind/metric)
            self._ensure_column("devices", "sensors_json", "TEXT NOT NULL DEFAULT '[]'")
            # modos declarados pelo satélite (informativos: a recusa é local ao satélite)
            self._ensure_column("devices", "read_only", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("devices", "unattended", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("models", "provider_id", "TEXT")  # fase 5
            # Capacidades do modelo: janela de contexto (NULL = desconhecida)
            # e visão — o spawn repassa ao core, o proxy filtra imagens.
            self._ensure_column("models", "context_window", "INTEGER")
            self._ensure_column("models", "vision", "INTEGER NOT NULL DEFAULT 0")
            # padrões por papel do chat (modo plano / modo execução); no máximo um modelo cada
            self._ensure_column("models", "default_plan", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("models", "default_execute", "INTEGER NOT NULL DEFAULT 0")
            # NAIE fase 1: capacidades de raciocínio/qualidade/implantação/roteamento
            self._ensure_column("models", "reasoning_levels", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column("models", "quality", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column("models", "deployment", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("models", "routing_enabled", "INTEGER NOT NULL DEFAULT 1")
            self._ensure_column("models", "allow_fallback", "INTEGER NOT NULL DEFAULT 1")
            self._ensure_column("models", "cached_input_price", "REAL")
            # i18n: idioma da interface escolhido pelo usuário (NULL = seguir o navegador)
            self._ensure_column("users", "language", "TEXT")
            self._ensure_column("usage_events", "strategy", "TEXT NOT NULL DEFAULT ''")
            # NAIE §0.1: quem atendeu de fato (nome lógico fica em `model`)
            self._ensure_column("usage_events", "upstream_model", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("usage_events", "provider_id", "TEXT NOT NULL DEFAULT ''")
            # Bancos antigos já têm session_id (CREATE original); o ensure
            # cobre os criados sem a coluna.
            self._ensure_column("usage_events", "session_id", "TEXT")
            self._ensure_column("providers", "api_key_enc", "TEXT")  # v2.1 §7.5
            # NAIE fase 5: versão do classificador que decidiu a linha de afinidade
            # ('' = linha legada, anterior ao classificador plugável) e o rastro
            # do classificador + comparação sombra no audit trail.
            self._ensure_column("session_routing_state", "classifier_version", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("routing_decisions", "classifier", "TEXT")
            self._ensure_column("routing_decisions", "classifier_score", "REAL")
            self._ensure_column("routing_decisions", "classifier_tier", "TEXT")
            self._ensure_column("routing_decisions", "classifier_shadow_tier", "TEXT")
            self._ensure_column("routing_decisions", "classifier_shadow_score", "REAL")
            self._ensure_column("routing_decisions", "affinity_reason", "TEXT")
            self._conn.commit()

    def _ensure_column(self, table: str, column: str, decl: str) -> None:
        cols = {
            str(r["name"])
            for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in cols:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    # --- users ---------------------------------------------------------
    def count_users(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return int(row["n"])

    def create_user(
        self,
        user_id: str,
        email: str,
        password_hash: str,
        role: str,
        plan_id: str | None,
        home_path: str,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO users(id, email, password_hash, role, status, "
                "plan_id, home_path, created_at)"
                " VALUES(?,?,?,?, 'active', ?, ?, ?)",
                (user_id, email, password_hash, role, plan_id, home_path, _now_iso()),
            )
            self._conn.commit()

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        return dict(row) if row else None

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def set_user_language(self, user_id: str, language: str | None) -> bool:
        """Grava o idioma da interface (``pt``/``en``/``es``; None = seguir o navegador)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE users SET language = ? WHERE id = ?", (language, user_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_users(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    # --- plans ----------------------------------------------------------
    def create_plan(
        self,
        plan_id: str,
        name: str,
        quota_monthly_usd: float | None,
        gate_weekly_pct: float,
        resets_per_month: int,
        reset_release_pct: float,
        reset_source: str,
        flags_json: str = "{}",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO plans(id, name, quota_monthly_usd, gate_weekly_pct,"
                " resets_per_month, reset_release_pct, reset_source, flags_json, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    plan_id,
                    name,
                    quota_monthly_usd,
                    gate_weekly_pct,
                    resets_per_month,
                    reset_release_pct,
                    reset_source,
                    flags_json,
                    _now_iso(),
                ),
            )
            self._conn.commit()

    def get_plan(self, plan_id: str | None) -> dict[str, Any] | None:
        if not plan_id:
            return None
        row = self._conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        return dict(row) if row else None

    def get_plan_by_name(self, name: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM plans WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def list_plans(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM plans ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def default_plan_id(self) -> str:
        """Plano 'default' ilimitado — criado no primeiro uso."""
        row = self.get_plan_by_name("default")
        if row:
            return str(row["id"])
        plan_id = "plan-default"
        self.create_plan(plan_id, "default", None, 25, 0, 20, "pool")
        return plan_id

    def update_plan(
        self,
        plan_id: str,
        *,
        name: str | None = None,
        quota_monthly_usd: float | None = None,
        gate_weekly_pct: float | None = None,
        resets_per_month: int | None = None,
        reset_release_pct: float | None = None,
        reset_source: str | None = None,
        flags_json: str | None = None,
    ) -> dict[str, Any] | None:
        """PATCH parcial — campos None permanecem como estão. Retorno None
        = grupo inexistente."""
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
            if row is None:
                return None
            merged = dict(row)
            if name is not None:
                merged["name"] = name
            if quota_monthly_usd is not None:
                merged["quota_monthly_usd"] = quota_monthly_usd
            if gate_weekly_pct is not None:
                merged["gate_weekly_pct"] = gate_weekly_pct
            if resets_per_month is not None:
                merged["resets_per_month"] = resets_per_month
            if reset_release_pct is not None:
                merged["reset_release_pct"] = reset_release_pct
            if reset_source is not None:
                merged["reset_source"] = reset_source
            if flags_json is not None:
                merged["flags_json"] = flags_json
            self._conn.execute(
                "UPDATE plans SET name=?, quota_monthly_usd=?, gate_weekly_pct=?,"
                " resets_per_month=?, reset_release_pct=?, reset_source=?, flags_json=?"
                " WHERE id=?",
                (
                    merged["name"],
                    merged["quota_monthly_usd"],
                    merged["gate_weekly_pct"],
                    merged["resets_per_month"],
                    merged["reset_release_pct"],
                    merged["reset_source"],
                    merged["flags_json"],
                    plan_id,
                ),
            )
            self._conn.commit()
            return merged

    # --- invites ---------------------------------------------------------
    def create_invite(
        self, token: str, email: str, plan_id: str | None, expires_at: str, created_by: str
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO invites(token, email, plan_id, expires_at, created_by, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (token, email, plan_id, expires_at, created_by, _now_iso()),
            )
            self._conn.commit()

    def get_invite(self, token: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM invites WHERE token = ?", (token,)).fetchone()
        return dict(row) if row else None

    def mark_invite_used(self, token: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "UPDATE invites SET used_at = ? WHERE token = ?", (_now_iso(), token)
            )
            self._conn.commit()

    def list_invites(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM invites ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    # --- reset de senha ----------------------------------------------------
    def create_password_reset(
        self, token_hash: str, user_id: str, expires_at: str, created_by: str
    ) -> None:
        """Um reset pendente por usuário: emitir outro invalida os anteriores."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (_now_iso(), user_id),
            )
            self._conn.execute(
                "INSERT INTO password_resets(token_hash, user_id, expires_at, created_by,"
                " created_at) VALUES(?,?,?,?,?)",
                (token_hash, user_id, expires_at, created_by, _now_iso()),
            )
            self._conn.commit()

    def get_password_reset(self, token_hash: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM password_resets WHERE token_hash = ?", (token_hash,)
        ).fetchone()
        return dict(row) if row else None

    def consume_password_reset(self, token_hash: str) -> bool:
        """Marca como usado de forma atômica; False se já usado (corrida)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE password_resets SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
                (_now_iso(), token_hash),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_user_password_hash(self, user_id: str, password_hash: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    # --- auth sessions -----------------------------------------------------
    def create_session(
        self,
        session_id: str,
        user_id: str,
        token_hash: str,
        expires_at: str,
        user_agent: str = "",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO auth_sessions(id, user_id, token_hash, created_at, "
                "expires_at, user_agent)"
                " VALUES(?,?,?,?,?,?)",
                (session_id, user_id, token_hash, _now_iso(), expires_at, user_agent),
            )
            self._conn.commit()

    def get_active_session(self, session_id: str) -> dict[str, Any] | None:
        """Sessão revogada/expirada ⇒ None — JWT curto valida contra esta tabela."""
        row = self._conn.execute(
            "SELECT * FROM auth_sessions WHERE id = ? AND revoked_at IS NULL AND expires_at > ?",
            (session_id, _now_iso()),
        ).fetchone()
        return dict(row) if row else None

    def revoke_session(self, session_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (_now_iso(), session_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def revoke_all_sessions(self, user_id: str) -> int:
        """Revoga TODAS as sessões ativas do usuário (ação de admin) —
        retorna quantas foram revogadas."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at = ?"
                " WHERE user_id = ? AND revoked_at IS NULL",
                (_now_iso(), user_id),
            )
            self._conn.commit()
            return cur.rowcount

    def revoke_other_sessions(self, user_id: str, keep_session_id: str | None) -> int:
        """Revoga as sessões ativas do usuário, exceto ``keep_session_id``."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at = ?"
                " WHERE user_id = ? AND revoked_at IS NULL AND id IS NOT ?",
                (_now_iso(), user_id, keep_session_id),
            )
            self._conn.commit()
            return cur.rowcount

    def list_sessions(self, user_id: str | None = None) -> list[dict[str, Any]]:
        if user_id:
            rows = self._conn.execute(
                "SELECT id, user_id, created_at, expires_at, revoked_at, user_agent"
                " FROM auth_sessions WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, user_id, created_at, expires_at, revoked_at, user_agent"
                " FROM auth_sessions ORDER BY created_at DESC LIMIT 500"
            ).fetchall()
        return [dict(r) for r in rows]

    # --- devices -----------------------------------------------------------
    def create_device(
        self,
        device_id: str,
        user_id: str,
        name: str,
        kind: str,
        token_hash: str,
        expires_at: str | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO devices(device_id, user_id, name, kind, token_hash, "
                "created_at, expires_at) VALUES(?,?,?,?,?,?,?)",
                (device_id, user_id, name, kind, token_hash, _now_iso(), expires_at),
            )
            self._conn.commit()

    def get_active_device_by_token_hash(
        self,
        token_hash: str,
        *,
        kinds: tuple[str, ...] | None = None,
        exclude_kinds: tuple[str, ...] = (),
    ) -> dict[str, Any] | None:
        # §14.1 onboarding: token de pareamento tem janela (expires_at) — fora
        # dela o device não autentica; após o primeiro hello o relo é limpo.
        # ``kinds`` restringe o tipo aceito; ``exclude_kinds`` recusa tipos que
        # NÃO são credencial da API geral (o token da extensão só serve em /ext).
        row = self._conn.execute(
            "SELECT * FROM devices WHERE token_hash = ? AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > ?) "
            "AND (access_expires_at IS NULL OR access_expires_at > ?)",
            (token_hash, _now_iso(), _now_iso()),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        if kinds is not None and d.get("kind") not in kinds:
            return None
        if d.get("kind") in exclude_kinds:
            return None
        return d

    # --- pairing codes (extensão Chrome) -----------------------------------
    def create_pairing_code(
        self,
        code_hash: str,
        user_id: str,
        kind: str,
        expires_at: str,
        *,
        alias: str | None = None,
        tags: list[str] | None = None,
        make_default: bool = False,
        invite_id: str | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO pairing_codes(code_hash, user_id, kind, created_at, expires_at,"
                " alias, tags_json, make_default, invite_id) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    code_hash, user_id, kind, _now_iso(), expires_at,
                    alias or None, json.dumps(tags or []), int(make_default), invite_id,
                ),
            )
            self._conn.commit()

    def get_pairing_invite(self, invite_id: str) -> dict[str, Any] | None:
        """Status do convite p/ a UI (quem gerou): nunca expõe o código em si."""
        row = self._conn.execute(
            "SELECT invite_id, user_id, kind, created_at, expires_at, used_at,"
            " consumed_device, alias FROM pairing_codes WHERE invite_id = ?",
            (invite_id,),
        ).fetchone()
        return dict(row) if row else None

    def set_pairing_consumed_device(self, code_hash: str, device_id: str) -> None:
        """Marca QUAL device consumiu o convite (depois da troca código→token)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE pairing_codes SET consumed_device = ? WHERE code_hash = ?",
                (device_id, code_hash),
            )
            self._conn.commit()

    def count_active_pairing_codes(self, user_id: str, kind: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM pairing_codes WHERE user_id = ? AND kind = ? "
            "AND used_at IS NULL AND expires_at > ?",
            (user_id, kind, _now_iso()),
        ).fetchone()
        return int(row["n"])

    def consume_pairing_code(self, code_hash: str, kind: str) -> dict[str, Any] | None:
        """Uso único e atômico: devolve a linha só se estava livre e dentro do prazo."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE pairing_codes SET used_at = ? WHERE code_hash = ? AND kind = ? "
                "AND used_at IS NULL AND expires_at > ?",
                (_now_iso(), code_hash, kind, _now_iso()),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                return None
        row = self._conn.execute(
            "SELECT * FROM pairing_codes WHERE code_hash = ?", (code_hash,)
        ).fetchone()
        return dict(row) if row else None

    def prune_pairing_codes(self) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM pairing_codes WHERE expires_at < ?",
                ((_dt_now_minus_days(1)),),
            )
            self._conn.commit()

    def list_devices_of_kind(self, user_id: str, kind: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT device_id, name, kind, created_at, last_seen, client_version, alias,"
            " tags_json, is_default, os, hostname, capabilities_json, allowed_roots_json,"
            " sensors_json, read_only, unattended, profile, refresh_expires_at"
            " FROM devices "
            "WHERE user_id = ? AND kind = ? AND revoked_at IS NULL ORDER BY created_at DESC",
            (user_id, kind),
        ).fetchall()
        return [dict(r) for r in rows]

    def set_device_session(
        self,
        device_id: str,
        *,
        access_hash: str,
        access_expires_at: str,
        refresh_hash: str,
        refresh_expires_at: str,
    ) -> None:
        """Emissão inicial (pareamento) de access curto + refresh rotativo."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET token_hash = ?, access_expires_at = ?, refresh_hash = ?, "
                "refresh_expires_at = ?, prev_refresh_hash = NULL, refresh_rotated_at = ? "
                "WHERE device_id = ?",
                (access_hash, access_expires_at, refresh_hash, refresh_expires_at, _now_iso(), device_id),
            )
            self._conn.commit()

    def rotate_device_refresh(
        self,
        device_id: str,
        presented_hash: str,
        *,
        access_hash: str,
        access_expires_at: str,
        refresh_hash: str,
        refresh_expires_at: str,
        grace_s: int,
    ) -> dict[str, Any] | None:
        """Troca atômica do refresh. Devolve a linha do device se rotacionou, senão ``None``.

        - refresh atual válido → rotaciona (o anterior fica em ``prev`` por ``grace_s``);
        - o ANTERIOR dentro da janela de graça → rotaciona de novo (a resposta anterior se
          perdeu na rede; sem isso um soluço de rede revogaria um dispositivo honesto);
        - o anterior FORA da janela = reuso (token roubado ou clone) → revoga o device;
        - qualquer outro valor/expirado/revogado → ``None`` sem efeito.
        """
        import datetime as _dt
        import hmac

        with self.write_lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE device_id = ? AND revoked_at IS NULL AND kind = 'satellite'",
                (device_id,),
            ).fetchone()
            if not row or not row["refresh_hash"]:
                return None
            d = dict(row)
            now = _now_iso()
            cur = str(d["refresh_hash"])
            prev = str(d.get("prev_refresh_hash") or "")
            if hmac.compare_digest(cur, presented_hash):
                if str(d.get("refresh_expires_at") or "") <= now:
                    return None
                old = cur
            elif prev and hmac.compare_digest(prev, presented_hash):
                rotated = str(d.get("refresh_rotated_at") or "")
                try:
                    age = (_dt.datetime.now(_dt.UTC) - _dt.datetime.fromisoformat(rotated)).total_seconds()
                except ValueError:
                    age = grace_s + 1
                if age > grace_s:
                    self._conn.execute(
                        "UPDATE devices SET revoked_at = ? WHERE device_id = ?", (now, device_id)
                    )
                    self._conn.commit()
                    d["_reuse"] = True
                    return d
                old = cur
            else:
                return None
            self._conn.execute(
                "UPDATE devices SET token_hash = ?, access_expires_at = ?, refresh_hash = ?, "
                "refresh_expires_at = ?, prev_refresh_hash = ?, refresh_rotated_at = ? "
                "WHERE device_id = ?",
                (access_hash, access_expires_at, refresh_hash, refresh_expires_at, old, now, device_id),
            )
            self._conn.commit()
            return d

    def mark_device_paired(self, device_id: str) -> None:
        """Primeiro hello bem-sucedido: consome a janela de pareamento.

        O token passa a ser o credential de reconexão do satélite (sem prazo).
        """
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET expires_at = NULL, last_seen = ? WHERE device_id = ?",
                (_now_iso(), device_id),
            )
            self._conn.commit()

    def touch_device(self, device_id: str, client_version: str | None = None) -> None:
        """Marca a última conexão (conectou/desconectou) do device.

        ``client_version`` (extensão do Chrome) só sobrescreve quando informada."""
        with self.write_lock:
            if client_version:
                self._conn.execute(
                    "UPDATE devices SET last_seen = ?, client_version = ? WHERE device_id = ?",
                    (_now_iso(), client_version, device_id),
                )
            else:
                self._conn.execute(
                    "UPDATE devices SET last_seen = ? WHERE device_id = ?", (_now_iso(), device_id)
                )
            self._conn.commit()

    def list_devices(self, user_id: str | None = None) -> list[dict[str, Any]]:
        if user_id:
            rows = self._conn.execute(
                "SELECT device_id, user_id, name, kind, last_seen, revoked_at"
                " FROM devices WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT device_id, user_id, name, kind, last_seen, revoked_at FROM devices"
            ).fetchall()
        return [dict(r) for r in rows]

    # --- multi-satélite: perfil do device ----------------------------------
    @staticmethod
    def slugify_alias(text: str) -> str:
        import re

        slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:32]
        return slug or "satellite"

    def alias_in_use(self, user_id: str, alias: str) -> bool:
        slug = self.slugify_alias(alias)
        return bool(
            self._conn.execute(
                "SELECT 1 FROM devices WHERE user_id = ? AND alias = ? AND revoked_at IS NULL",
                (user_id, slug),
            ).fetchone()
        )

    def assign_alias(self, user_id: str, device_id: str, base: str) -> str:
        """Dá ao device um alias único por usuário (``base``, ``base-2``…).

        Idempotente: se o device já tem alias, devolve-o sem mudar."""
        with self.write_lock:
            cur = self._conn.execute(
                "SELECT alias FROM devices WHERE device_id = ? AND user_id = ?",
                (device_id, user_id),
            ).fetchone()
            if cur is None:
                return ""
            if cur["alias"]:
                return str(cur["alias"])
            taken = {
                str(r["alias"])
                for r in self._conn.execute(
                    "SELECT alias FROM devices WHERE user_id = ? AND alias IS NOT NULL",
                    (user_id,),
                ).fetchall()
            }
            root = self.slugify_alias(base)
            alias, n = root, 2
            while alias in taken or alias == "server":  # 'server' = sandbox do gateway
                alias = f"{root}-{n}"
                n += 1
            self._conn.execute(
                "UPDATE devices SET alias = ? WHERE device_id = ?", (alias, device_id)
            )
            self._conn.commit()
            return alias

    def get_device(self, user_id: str, device_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM devices WHERE device_id = ? AND user_id = ? AND revoked_at IS NULL",
            (device_id, user_id),
        ).fetchone()
        return dict(row) if row else None

    def update_device_hello(
        self,
        device_id: str,
        *,
        os_name: str | None,
        hostname: str | None,
        capabilities: list[str],
        allowed_roots: list[str],
        read_only: bool = False,
        unattended: bool = False,
        profile: str | None = None,
    ) -> None:
        """Persiste o que o satélite declara no ``hello`` (não toca alias/tags/default)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET os = ?, hostname = ?, capabilities_json = ?,"
                " allowed_roots_json = ?, read_only = ?, unattended = ?, profile = ? WHERE device_id = ?",
                (
                    os_name,
                    hostname,
                    json.dumps(capabilities, ensure_ascii=False),
                    json.dumps(allowed_roots, ensure_ascii=False),
                    int(read_only),
                    int(unattended),
                    profile,
                    device_id,
                ),
            )
            self._conn.commit()

    def update_device_sensors(self, device_id: str, sensors: list[dict[str, str]]) -> None:
        """Lista de sensores locais que o satélite anuncia (hello ou frame ``sensors``)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET sensors_json = ? WHERE device_id = ?",
                (json.dumps(sensors, ensure_ascii=False), device_id),
            )
            self._conn.commit()

    def update_device_profile(
        self,
        user_id: str,
        device_id: str,
        *,
        alias: str | None = None,
        tags: list[str] | None = None,
        is_default: bool | None = None,
    ) -> str | None:
        """Edição do usuário. Devolve None se ok, ou o código do erro
        (``not_found`` | ``alias_taken`` | ``alias_reserved``)."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT device_id FROM devices WHERE device_id = ? AND user_id = ?"
                " AND revoked_at IS NULL",
                (device_id, user_id),
            ).fetchone()
            if row is None:
                return "not_found"
            if alias is not None:
                slug = self.slugify_alias(alias)
                if slug == "server":
                    return "alias_reserved"
                clash = self._conn.execute(
                    "SELECT 1 FROM devices WHERE user_id = ? AND alias = ? AND device_id != ?",
                    (user_id, slug, device_id),
                ).fetchone()
                if clash:
                    return "alias_taken"
                self._conn.execute(
                    "UPDATE devices SET alias = ? WHERE device_id = ?", (slug, device_id)
                )
            if tags is not None:
                clean = sorted({self.slugify_alias(t) for t in tags if str(t).strip()})[:12]
                self._conn.execute(
                    "UPDATE devices SET tags_json = ? WHERE device_id = ?",
                    (json.dumps(clean), device_id),
                )
            if is_default is True:
                self._conn.execute(
                    "UPDATE devices SET is_default = 0 WHERE user_id = ?", (user_id,)
                )
                self._conn.execute(
                    "UPDATE devices SET is_default = 1 WHERE device_id = ?", (device_id,)
                )
            elif is_default is False:
                self._conn.execute(
                    "UPDATE devices SET is_default = 0 WHERE device_id = ?", (device_id,)
                )
            self._conn.commit()
            return None

    def revoke_device(self, device_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE devices SET revoked_at = ? WHERE device_id = ? AND revoked_at IS NULL",
                (_now_iso(), device_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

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
    ) -> None:
        if session_id is None:
            session_id = USAGE_SESSION.get() or None
        if strategy is None:
            strategy = USAGE_STRATEGY.get()  # rótulo publicado pelo proxy LLM
        ambient_upstream, ambient_provider = USAGE_UPSTREAM.get()
        if upstream_model is None:
            upstream_model = ambient_upstream
        if provider_id is None:
            provider_id = ambient_provider
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO usage_events(user_id, ts, kind, model, input_tokens,"
                " output_tokens, cost_usd, session_id, call_ref, strategy,"
                " upstream_model, provider_id)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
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
        """Agregado por usuário; start/end (ISO) recortam a janela — a UI do
        admin usa o mês corrente no diálogo do usuário."""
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
            " SUM(output_tokens) AS output_tokens, SUM(cost_usd) AS cost_usd"
            " FROM usage_events"
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = self._conn.execute(sql + " GROUP BY user_id", args).fetchall()
        return {"rows": [dict(r) for r in rows][:limit]}

    def session_usage(self, user_id: str | None = None) -> dict[str, dict[str, Any]]:
        """Agregado POR SESSÃO (GROUP BY session_id) — base do merge do
        overview de sessões: tokens in+out, custo, nº de chamadas e último
        ts por session_id. Eventos sem session_id (embedding, reconcílio
        de quota) não criam linha. Filtro opcional por usuário."""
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
        """Agregado POR MODELO × ESTRATÉGIA (fase 5) — base do relatório
        /admin/usage/models. strategy '' = escolha direta de modelo;
        'automatic' = roteador por complexidade; senão a estratégia explícita
        (economy/balanced/performance/local) que resolveu o pedido."""
        sql = (
            "SELECT model, strategy, COUNT(*) AS calls,"
            " COALESCE(SUM(input_tokens), 0) AS input_tokens,"
            " COALESCE(SUM(output_tokens), 0) AS output_tokens,"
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

    # --- pending_local_op (pendências de satélite) -------------------------
    def insert_terminal_audit(
        self,
        *,
        user_id: str,
        op_id: str,
        command: str,
        cwd: str,
        exit_code: int | None,
        status: str,
        duration_ms: int,
        out_bytes: int,
        container: str,
        destination: str = "server",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO terminal_audit(ts, user_id, op_id, destination, command,"
                " cwd, exit_code, status, duration_ms, out_bytes, container)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _now_iso(), user_id, op_id, destination, command[:4000], cwd,
                    exit_code, status, duration_ms, out_bytes, container,
                ),
            )
            self._conn.commit()

    def list_terminal_audit(self, limit: int = 100, user_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM terminal_audit"
        params: list = []
        if user_id:
            sql += " WHERE user_id = ?"
            params.append(user_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def insert_socket_audit(
        self, *, user_id: str, op_id: str, host: str, port: int, protocol: str,
        ip: str, status: str, duration_ms: int, bytes_out: int, bytes_in: int,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO socket_audit(ts, user_id, op_id, host, port, protocol, ip,"
                " status, duration_ms, bytes_out, bytes_in) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (_now_iso(), user_id, op_id, host[:255], port, protocol, ip, status,
                 duration_ms, bytes_out, bytes_in),
            )
            self._conn.commit()

    def list_socket_audit(self, limit: int = 100, user_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM socket_audit"
        params: list = []
        if user_id:
            sql += " WHERE user_id = ?"
            params.append(user_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def insert_pending_op(
        self,
        op_id: str,
        user_id: str,
        device_id: str,
        call_json: str,
        tool: str,
        mutable: bool,
        parked_at: str,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO pending_ops(op_id, user_id, device_id, call, tool,"
                " mutable, parked_at, status, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    op_id,
                    user_id,
                    device_id,
                    call_json,
                    tool,
                    int(mutable),
                    parked_at,
                    "queued",
                    _now_iso(),
                ),
            )
            self._conn.commit()

    def expire_old_pending(self, cutoff_iso: str) -> int:
        """Park > TTL ⇒ expired (nunca executa silenciosamente — pending-ops.md)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE pending_ops SET status = 'expired', updated_at = ?"
                " WHERE status IN ('queued','delivered') AND parked_at < ?",
                (_now_iso(), cutoff_iso),
            )
            self._conn.commit()
            return cur.rowcount

    def queued_pending_ops(self, device_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM pending_ops WHERE device_id = ? AND status = 'queued'"
            " ORDER BY parked_at",
            (device_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def queued_pending_ops_for_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM pending_ops WHERE user_id = ? AND status = 'queued'"
            " ORDER BY parked_at",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def queued_pending_ops_for_device(self, user_id: str, device_id: str) -> list[dict[str, Any]]:
        """Ops queued destinadas a este device + as sem alvo (legado, device_id='')."""
        rows = self._conn.execute(
            "SELECT * FROM pending_ops WHERE user_id = ? AND status = 'queued'"
            " AND (device_id = ? OR device_id = '') ORDER BY parked_at",
            (user_id, device_id),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_pending_op_by_call_id(self, call_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM pending_ops WHERE call LIKE ? AND status IN ('queued','delivered')",
            (f'%"{call_id}"%',),
        ).fetchone()
        return dict(row) if row else None

    def get_pending_op(self, op_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM pending_ops WHERE op_id = ?", (op_id,)
        ).fetchone()
        return dict(row) if row else None

    def set_pending_op_status(
        self, op_id: str, status: str, result: str | None = None
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "UPDATE pending_ops SET status = ?, result = COALESCE(?, result),"
                " updated_at = ? WHERE op_id = ?",
                (status, result, _now_iso(), op_id),
            )
            self._conn.commit()

    # --- credenciais de site (escopo user; segredo cifrado em repouso) ------
    def upsert_site_credential(
        self, cred_id: str, user_id: str, domain: str, username: str, password_enc: str
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO site_credentials(id, user_id, domain, username, "
                "password_enc, updated_at)"
                " VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(user_id, domain) DO UPDATE SET"
                " username=excluded.username, password_enc=excluded.password_enc,"
                " updated_at=excluded.updated_at",
                (cred_id, user_id, domain, username, password_enc, _now_iso()),
            )
            self._conn.commit()

    def get_site_credential(self, user_id: str, domain: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM site_credentials WHERE user_id = ? AND domain = ?",
            (user_id, domain),
        ).fetchone()
        return dict(row) if row else None

    def list_site_credentials(self, user_id: str) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT id, user_id, domain, username, updated_at FROM site_credentials"
                " WHERE user_id = ? ORDER BY domain",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- service credentials (§7.1) — valores write-only -------------------

    def upsert_credential(
        self, cred_id: str, scope: str, owner_id: str, name: str,
        value_enc: str, kind: str,
    ) -> str:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO credentials(id, scope, owner_id, name, value_enc,"
                " kind, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(scope, owner_id, name) DO UPDATE SET"
                " value_enc=excluded.value_enc, kind=excluded.kind,"
                " updated_at=excluded.updated_at",
                (cred_id, scope, owner_id, name, value_enc, kind, _now_iso(), _now_iso()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id FROM credentials WHERE scope=? AND owner_id=? AND name=?",
                (scope, owner_id, name),
            ).fetchone()
        return str(row["id"])

    def list_credentials(self, scope: str, owner_id: str) -> list[dict[str, Any]]:
        """Metadados only — o valor NUNCA sai do control plane (§7.1)."""
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT id, scope, owner_id, name, kind, created_at, updated_at"
                " FROM credentials WHERE scope=? AND owner_id=? ORDER BY name",
                (scope, owner_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_credential(self, cred_id: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute(
                "SELECT id, scope, owner_id, name, value_enc, kind FROM credentials"
                " WHERE id=?",
                (cred_id,),
            ).fetchone()
        return dict(row) if row else None

    def delete_credential(self, cred_id: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM credential_grants WHERE credential_id=?", (cred_id,)
            )
            self._conn.execute("DELETE FROM credentials WHERE id=?", (cred_id,))
            self._conn.commit()

    def set_credential_grants(
        self, cred_id: str, grants: list[dict[str, str]]
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM credential_grants WHERE credential_id=?", (cred_id,)
            )
            for g in grants:
                self._conn.execute(
                    "INSERT INTO credential_grants(credential_id, subject_type,"
                    " subject_id, created_at) VALUES(?,?,?,?)",
                    (cred_id, g["subject_type"], g["subject_id"], _now_iso()),
                )
            self._conn.commit()

    def list_credential_grants(self, cred_id: str) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT subject_type, subject_id FROM credential_grants"
                " WHERE credential_id=? ORDER BY subject_type, subject_id",
                (cred_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def resolve_credentials_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Set entitulado de um usuário (§7.1): privadas do próprio ∪ org
        concedidas a ele (direto/plano) ∪ org concedidas a skills."""
        uid = str(user["id"])
        plan_id = str(user.get("plan_id") or "")
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT id, scope, owner_id, name, value_enc, kind, updated_at"
                " FROM credentials"
                " WHERE (scope='user' AND owner_id=?)"
                "   OR (scope='org' AND (id IN ("
                "       SELECT credential_id FROM credential_grants"
                "        WHERE (subject_type='user' AND subject_id=?)"
                "           OR (subject_type='plan' AND subject_id=?)"
                "           OR (subject_type='skill' AND subject_id IN ("
                "               SELECT skill FROM skill_grants WHERE user_id=?"
                "               UNION SELECT skill FROM org_skill_access"
                "                WHERE group_id='*' OR group_id=?)))))"
                # org primeiro, user por último: a credencial PRÓPRIA do usuário
                # vence a corporativa de mesmo nome quando injetadas no env.
                " ORDER BY CASE scope WHEN 'org' THEN 0 ELSE 1 END",
                (uid, uid, plan_id, uid, plan_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def grant_skill(self, user_id: str, skill: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO skill_grants(user_id, skill, granted_at)"
                " VALUES(?,?,?)",
                (user_id, skill, _now_iso()),
            )
            self._conn.commit()

    def revoke_skill(self, user_id: str, skill: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM skill_grants WHERE user_id = ? AND skill = ?",
                (user_id, skill),
            )
            self._conn.commit()

    def granted_skills(self, user_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT skill FROM skill_grants WHERE user_id = ?", (user_id,)
        ).fetchall()
        return [str(r["skill"]) for r in rows]

    # --- catálogo de skills (publicar → clonar → promover) -------------------

    def effective_org_skills(self, user: dict[str, Any]) -> set[str]:
        """Skills org visíveis ao usuário: grant individual ∪ acesso por
        grupo (`org_skill_access`, '*' = todos)."""
        uid = str(user["id"])
        plan_id = str(user.get("plan_id") or "")
        rows = self._conn.execute(
            "SELECT skill FROM skill_grants WHERE user_id=? "
            "UNION SELECT skill FROM org_skill_access WHERE group_id='*' OR group_id=?",
            (uid, plan_id),
        ).fetchall()
        return {str(r["skill"]) for r in rows}

    def set_org_skill_access(self, skill: str, groups: list[str]) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM org_skill_access WHERE skill=?", (skill,))
            for g in sorted(set(groups)):
                self._conn.execute(
                    "INSERT INTO org_skill_access(skill, group_id) VALUES(?, ?)", (skill, g)
                )
            self._conn.commit()

    def org_skill_access(self, skill: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT group_id FROM org_skill_access WHERE skill=? ORDER BY group_id", (skill,)
        ).fetchall()
        return [str(r["group_id"]) for r in rows]

    def catalog_get(self, name: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM skill_catalog WHERE name=?", (name,)).fetchone()
        return dict(row) if row else None

    def catalog_list(self, include_withdrawn: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM skill_catalog"
        if not include_withdrawn:
            q += " WHERE status='published'"
        return [dict(r) for r in self._conn.execute(q + " ORDER BY name").fetchall()]

    def catalog_publish(
        self, name: str, owner_id: str, description: str, sha256: str,
        requires_keys_json: str, scan_report_json: str,
    ) -> int:
        """Nova versão imutável; cria o item na 1ª publicação. Devolve a versão."""
        now = _now_iso()
        with self.write_lock:
            cur = self.catalog_get(name)
            version = (int(cur["latest_version"]) + 1) if cur else 1
            if cur is None:
                self._conn.execute(
                    "INSERT INTO skill_catalog(name, owner_id, description, latest_version,"
                    " created_at, updated_at) VALUES(?,?,?,?,?,?)",
                    (name, owner_id, description, version, now, now),
                )
            else:
                self._conn.execute(
                    "UPDATE skill_catalog SET description=?, latest_version=?, status='published',"
                    " updated_at=? WHERE name=?",
                    (description, version, now, name),
                )
            self._conn.execute(
                "INSERT INTO skill_catalog_versions(name, version, sha256, requires_keys_json,"
                " scan_report_json, published_at) VALUES(?,?,?,?,?,?)",
                (name, version, sha256, requires_keys_json, scan_report_json, now),
            )
            self._conn.commit()
        return version

    def catalog_version(self, name: str, version: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM skill_catalog_versions WHERE name=? AND version=?", (name, version)
        ).fetchone()
        return dict(row) if row else None

    def catalog_set(self, name: str, **cols: Any) -> None:
        allowed = {"status", "tier"}
        assert set(cols) <= allowed
        sets = ", ".join(f"{k}=?" for k in cols)
        with self.write_lock:
            self._conn.execute(
                f"UPDATE skill_catalog SET {sets}, updated_at=? WHERE name=?",
                (*cols.values(), _now_iso(), name),
            )
            self._conn.commit()

    def record_clone(self, user_id: str, skill: str, origin_name: str, origin_version: int) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO skill_clones(user_id, skill, origin_name, origin_version, cloned_at)"
                " VALUES(?,?,?,?,?) ON CONFLICT(user_id, skill) DO UPDATE SET"
                " origin_name=excluded.origin_name, origin_version=excluded.origin_version,"
                " cloned_at=excluded.cloned_at",
                (user_id, skill, origin_name, origin_version, _now_iso()),
            )
            self._conn.commit()

    def clone_updates(self, user_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT c.skill, c.origin_name, c.origin_version, k.latest_version"
            " FROM skill_clones c JOIN skill_catalog k ON k.name=c.origin_name"
            " WHERE c.user_id=? AND k.status='published' AND k.latest_version>c.origin_version",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def catalog_audit(
        self, actor: str, action: str, name: str, version: int | None = None, detail: str = ""
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO skill_catalog_audit(ts, actor, action, name, version, detail)"
                " VALUES(?,?,?,?,?,?)",
                (_now_iso(), actor, action, name, version, detail),
            )
            self._conn.commit()

    def revoke_skill_everywhere(self, skill: str) -> None:
        """Demote: tira grants individuais e acesso por grupo."""
        with self.write_lock:
            self._conn.execute("DELETE FROM skill_grants WHERE skill=?", (skill,))
            self._conn.execute("DELETE FROM org_skill_access WHERE skill=?", (skill,))
            self._conn.commit()

    # --- §14.1 overrides de skills por usuário -------------------------------

    def set_skill_override(self, user_id: str, skill: str, enabled: bool) -> None:
        """Toggle explícito do usuário (ligado ou desligado persistem)."""
        self._conn.execute(
            "INSERT INTO skill_overrides(user_id, skill, enabled, updated_at) "
            "VALUES(?, ?, ?, ?) ON CONFLICT(user_id, skill) "
            "DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
            (user_id, skill, 1 if enabled else 0, _now_iso()),
        )
        self._conn.commit()

    def skill_overrides(self, user_id: str) -> dict[str, bool]:
        """Todos os toggles explícitos do usuário (para a UI)."""
        rows = self._conn.execute(
            "SELECT skill, enabled FROM skill_overrides WHERE user_id = ?", (user_id,)
        ).fetchall()
        return {str(r["skill"]): bool(r["enabled"]) for r in rows}

    def disabled_skills(self, user_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT skill FROM skill_overrides WHERE user_id = ? AND enabled = 0",
            (user_id,),
        ).fetchall()
        return [str(r["skill"]) for r in rows]

    # --- grupos ("planos") — skills por grupo; quota é EXCLUSIVAMENTE do
    #     grupo (associação usuário→grupo via set_user_group) ---------------

    def set_group_skill(self, group_id: str, skill: str, enabled: bool) -> None:
        """enabled=1 concede (além do seed); enabled=0 nega (remove do seed)."""
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO group_skills(group_id, skill, enabled, updated_at) "
                "VALUES(?, ?, ?, ?) ON CONFLICT(group_id, skill) "
                "DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
                (group_id, skill, 1 if enabled else 0, _now_iso()),
            )
            self._conn.commit()

    def get_group_skills(self, group_id: str) -> dict[str, bool]:
        """Todos os toggles de skill do grupo (ausência = segue o seed/grants)."""
        rows = self._conn.execute(
            "SELECT skill, enabled FROM group_skills WHERE group_id = ?", (group_id,)
        ).fetchall()
        return {str(r["skill"]): bool(r["enabled"]) for r in rows}

    def delete_group_skill(self, group_id: str, skill: str) -> bool:
        """Remove a linha do grupo — volta a valer o universo base (seed ∪ grants)."""
        with self.write_lock:
            cur = self._conn.execute(
                "DELETE FROM group_skills WHERE group_id = ? AND skill = ?",
                (group_id, skill),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_user_group(self, user_id: str, group_id: str) -> bool:
        """Associa o usuário a um grupo (users.plan_id). False = usuário ou
        grupo inexistente — nada muda (a rota desambigua o 404).

        O teto do grupo NOVO vale imediatamente para baixo: se o estado do
        período corrente carrega allowance do grupo antigo (maior), ele é
        clampeado — o consumo acumulado não migra. Folga (grupo mais
        generoso) só abre no período seguinte: allowance é snapshot do
        período (mesma semântica de editar o plano)."""
        with self.write_lock:
            if (
                self._conn.execute(
                    "SELECT 1 FROM users WHERE id = ?", (user_id,)
                ).fetchone() is None
                or self._conn.execute(
                    "SELECT 1 FROM plans WHERE id = ?", (group_id,)
                ).fetchone() is None
            ):
                return False
            self._conn.execute(
                "UPDATE users SET plan_id = ? WHERE id = ?", (group_id, user_id)
            )
            new_quota = self._conn.execute(
                "SELECT quota_monthly_usd FROM plans WHERE id = ?", (group_id,)
            ).fetchone()["quota_monthly_usd"]
            if new_quota is not None:
                # Clamp só do período corrente (a linha mais recente —
                # period_key "YYYY-MM" ordena lexicograficamente). Estados
                # de períodos anteriores estão mortos e não são tocados.
                row = self._conn.execute(
                    "SELECT period_key, allowance_usd FROM quota_state"
                    " WHERE user_id = ? ORDER BY period_key DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
                if (
                    row is not None
                    and row["allowance_usd"] is not None
                    and float(row["allowance_usd"]) > float(new_quota)
                ):
                    self._conn.execute(
                        "UPDATE quota_state SET allowance_usd = ?, updated_at = ?"
                        " WHERE user_id = ? AND period_key = ?",
                        (float(new_quota), _now_iso(), user_id, row["period_key"]),
                    )
            self._conn.commit()
            return True

    # --- modelos + roteador (catálogo LLM no DB) -----------------------------
    #
    # Política DB × platform.toml (ver llm_proxy.resolve_model): tabela vazia
    # ⇒ o proxy espelha o toml; populada ⇒ o DB é a fonte da verdade. O seed
    # do boot (routes_models.seed_models_from_config) preenche a partir do
    # toml, então em produção o DB nasce populado.
    #
    # "Default único": upsert com is_default=1 promove e desmarca os demais
    # (mesma transação, sob write_lock). `auto` é nome reservado do roteador —
    # a validação fica na camada de rotas.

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
        """Marca/desmarca `name` como modelo padrão do papel `plan` ou `execute`.

        Único por papel (marcar promove e desmarca o anterior, na mesma transação). Fica FORA de
        `upsert_model` de propósito: o upsert reescreve a linha inteira e uma edição qualquer
        zeraria o papel. Devolve False se o modelo não existe."""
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
        """Remove o modelo e limpa referências órfãs na mesma transação —
        o roteador nunca aponta para modelo inexistente e as estratégias
        que o usavam como principal deixam de existir (missing); quando ele
        era só fallback, o campo volta a NULL sem desconfigurar a estratégia."""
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
        """Renomeia o modelo (troca de PK) e CASCEATA as referências numa
        ÚNICA transação: model_strategies (model e fallback), router_config
        (default/fallback/complex) e os gates {"models": [...]} de TODOS os
        grupos (flags_json — JSON surgery no mesmo padrão de
        capabilities.plan_flags/routes_groups: parse tolerante, reescreve só
        o grupo cujo gate contém o nome antigo, preserva o resto do objeto).
        usage_events NÃO muda: o histórico é fato passado e fica no nome
        antigo — o relatório por modelo mostra os dois nomes lado a lado
        quando houve rename. False = modelo antigo inexistente OU nome novo
        já ocupado (a rota valida ambos antes — 404/409; aqui é cinto e
        suspensor: nenhum UPDATE parcial)."""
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
                    continue  # flags ilegíveis: não corrompe o resto da cascata
                if not isinstance(flags, dict):
                    continue
                gate = flags.get("models")
                if not isinstance(gate, list) or not any(str(m) == old for m in gate):
                    continue
                flags["models"] = [new if str(m) == old else m for m in gate]
                self._conn.execute(
                    "UPDATE plans SET flags_json = ? WHERE id = ?",
                    (json.dumps(flags, ensure_ascii=False), plan["id"]),
                )
            self._conn.commit()
            return True

    def get_global_setting(self, key: str) -> dict[str, Any] | None:
        """Config global do admin (JSON objeto) ou None se nunca gravada."""
        row = self._conn.execute(
            "SELECT value_json FROM global_settings WHERE key = ?", (key,)
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def set_global_setting(self, key: str, value: dict[str, Any]) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO global_settings(key, value_json, updated_at) VALUES(?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,"
                " updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), _now_iso()),
            )
            self._conn.commit()

    # --- dashboards publicados (slug permanente: despublicar não libera) -----
    def get_published_dashboard(self, slug: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM published_dashboards WHERE slug = ?", (slug,)
        ).fetchone()
        return dict(row) if row else None

    def published_dashboard_owners(self) -> set[str]:
        """Donos com ao menos um dashboard publicado (published=1) — consulta barata."""
        rows = self._conn.execute(
            "SELECT DISTINCT owner_user_id FROM published_dashboards WHERE published = 1"
        ).fetchall()
        return {str(r["owner_user_id"]) for r in rows}

    def upsert_published_dashboard(
        self,
        slug: str,
        owner_user_id: str,
        *,
        title: str,
        access: str,
        group_ids: list[str],
        user_ids: list[str],
        snapshot: dict[str, Any],
        branding: dict[str, Any] | None,
        updated_at: str,
    ) -> int | None:
        """Cria/atualiza e devolve a nova ``version``; None se o slug é de outro dono."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT owner_user_id, version FROM published_dashboards WHERE slug = ?",
                (slug,),
            ).fetchone()
            if row and str(row["owner_user_id"]) != owner_user_id:
                return None
            version = int(row["version"]) + 1 if row else 1
            self._conn.execute(
                "INSERT INTO published_dashboards(slug, owner_user_id, title, access,"
                " group_ids_json, user_ids_json, snapshot_json, branding_json, version,"
                " updated_at, published) VALUES(?,?,?,?,?,?,?,?,?,?,1)"
                " ON CONFLICT(slug) DO UPDATE SET title=excluded.title,"
                " access=excluded.access, group_ids_json=excluded.group_ids_json,"
                " user_ids_json=excluded.user_ids_json, snapshot_json=excluded.snapshot_json,"
                " branding_json=excluded.branding_json, version=excluded.version,"
                " updated_at=excluded.updated_at, published=1",
                (
                    slug, owner_user_id, title, access,
                    json.dumps(group_ids), json.dumps(user_ids),
                    json.dumps(snapshot, ensure_ascii=False),
                    json.dumps(branding, ensure_ascii=False) if branding else None,
                    version, updated_at,
                ),
            )
            self._conn.commit()
            return version

    def unpublish_dashboard(self, slug: str, owner_user_id: str) -> bool | None:
        """True = despublicado; False = slug inexistente; None = de outro dono."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT owner_user_id FROM published_dashboards WHERE slug = ?", (slug,)
            ).fetchone()
            if not row:
                return False
            if str(row["owner_user_id"]) != owner_user_id:
                return None
            self._conn.execute(
                "UPDATE published_dashboards SET published = 0, version = version + 1"
                " WHERE slug = ?",
                (slug,),
            )
            self._conn.commit()
            return True

    def delete_global_setting(self, key: str) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM global_settings WHERE key = ?", (key,))
            self._conn.commit()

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
    # Provedor agrupa base_url + a auth da chave: `api_key_enc` (ciphertext
    # Fernet do gateway — MESMO mecanismo das credenciais de site; o
    # plaintext nunca toca o DB nem sai por API — as listagens devolvem só
    # has_key) e `api_key_env` (NOME da env var, legado S1, fallback).
    # Resolução da auth no llm_proxy: api_key_enc > api_key_env > sem
    # Authorization (provedor local sem key). `local` marca upstream privado
    # — insumo da restrição da estratégia "local" (nunca rotear para cloud).
    # O modelo com provider_id herda base_url/auth do provedor NA RESOLUÇÃO
    # (llm_proxy._entry_from_row): provedor ausente/desabilitado deixa o
    # modelo irresolúvel (404).

    def create_provider(
        self,
        provider_id: str,
        name: str,
        base_url: str | None,
        api_key_env: str | None,
        local: bool,
        enabled: bool,
        api_key_enc: str | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO providers(id, name, base_url, api_key_env, local,"
                " enabled, updated_at, api_key_enc) VALUES(?,?,?,?,?,?,?,?)",
                (
                    provider_id,
                    name,
                    base_url,
                    api_key_env,
                    1 if local else 0,
                    1 if enabled else 0,
                    _now_iso(),
                    api_key_enc,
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
        """Grava (ou, com None, REMOVE) o ciphertext da chave do provedor.
        False = provedor inexistente. O plaintext nunca passa por aqui —
        o chamador cifra (security.encrypt_secret) e descarta o original."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE providers SET api_key_enc = ?, updated_at = ? WHERE id = ?",
                (enc, _now_iso(), provider_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    # --- models: vínculo com provedor (v2.1 §7.5) -----------------------------
    #
    # O modelo nasce SEMPRE com provedor (POST/PATCH exigem provider_id) e
    # o nome lógico fica estável no usage enquanto o upstream_model muda.
    # set_model_provider é a peça da migração de boot: reponta linhas legadas
    # (provider_id NULL) para provedores derivados de (base_url, api_key_env).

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
    # Uma linha por estratégia explícita (economy/balanced/performance/local);
    # "automatic" continua no router_config (heurística de complexidade).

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

    # --- afinidade de sessão (NAIE 3.1) ------------------------------------
    # Estado de roteamento por (usuário, sessão de chat, pedido normalizado):
    # o gateway reaproveita o modelo escolhido dentro da conversa (estabilidade
    # + cache de prompt do provedor). Só o proxy LLM escreve aqui.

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
        """Apaga o estado da sessão (todas as chaves de pedido, ou só uma).
        Retorna quantas linhas saíram."""
        sql = "DELETE FROM session_routing_state WHERE user_id = ? AND session_id = ?"
        args: tuple[Any, ...] = (user_id, session_id)
        if requested_key is not None:
            sql += " AND requested_key = ?"
            args += (requested_key,)
        with self.write_lock:
            cur = self._conn.execute(sql, args)
            self._conn.commit()
            return cur.rowcount

    # --- audit trail de roteamento (NAIE fase 4) ----------------------------
    # Só metadados de roteamento — nunca conteúdo de mensagem nem segredo.

    def insert_routing_decision(self, **fields: Any) -> int:
        """Grava uma decisão e devolve o id. Colunas desconhecidas = TypeError
        (typo não pode virar dado perdido). Poda oportunista: no máximo uma
        vez por hora, no caminho de escrita."""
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
        """Completa o desfecho de uma decisão já gravada (custo real, status,
        latência…). Só as colunas de desfecho são aceitas."""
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
        """Apaga decisões mais antigas que `days`. Devolve quantas saíram."""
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
        """Mais recentes primeiro (id desc), paginação por cursor `before_id`.
        Resolve o e-mail do usuário (None se o usuário não existe mais)."""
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
        """Agregados das decisões dos últimos `days` dias."""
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
            # por que a afinidade reaproveitou o modelo (tool_loop|same_or_lower_tier)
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
            # NAIE 5: tier do ONNX (sombra) × tier do heurístico servido
            "classifier_shadow": {
                "compared": c_compared,
                "agree": c_agree,
                "disagree": c_compared - c_agree,
            },
        }
