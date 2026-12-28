# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Schema DDL + idempotent column migrations (statement order is load-bearing).

Long on purpose: ``SCHEMA`` is the single declarative DDL script (tables,
indexes and the append-only triggers on ``offboard_audit``) and is cohesive —
splitting it would only scatter foreign-key/trigger context. Migrations run in
the same order as before the db.py split.
"""

from __future__ import annotations

from ._base import StoreBase

SCHEMA = """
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
  upstream_model TEXT NOT NULL DEFAULT '', provider_id TEXT NOT NULL DEFAULT '',
  cached_input_tokens INTEGER NOT NULL DEFAULT 0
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
CREATE TABLE IF NOT EXISTS connections(
  id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, type TEXT NOT NULL,
  config_json TEXT NOT NULL DEFAULT '{}', secrets_enc TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS connection_access(
  connection_id TEXT NOT NULL, group_id TEXT NOT NULL,
  PRIMARY KEY(connection_id, group_id)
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
CREATE TABLE IF NOT EXISTS handover_grants(
  id TEXT PRIMARY KEY, source_user_id TEXT NOT NULL, recipient_user_id TEXT NOT NULL,
  granted_by TEXT NOT NULL, reason TEXT NOT NULL, include_history INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_handover_grants_recipient ON handover_grants(recipient_user_id);
CREATE INDEX IF NOT EXISTS ix_handover_grants_source ON handover_grants(source_user_id);
CREATE TABLE IF NOT EXISTS offboard_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL,
  target_user TEXT NOT NULL, recipient TEXT NOT NULL DEFAULT '', action TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '', detail_json TEXT NOT NULL DEFAULT '{}',
  op_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_offboard_audit_target ON offboard_audit(target_user, id);
CREATE TRIGGER IF NOT EXISTS offboard_audit_no_update BEFORE UPDATE ON offboard_audit
BEGIN SELECT RAISE(ABORT, 'offboard_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS offboard_audit_no_delete BEFORE DELETE ON offboard_audit
BEGIN SELECT RAISE(ABORT, 'offboard_audit is append-only'); END;
CREATE TABLE IF NOT EXISTS shared_folders(
  id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL COLLATE NOCASE,
  owner_user_id TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shared_folder_grants(
  folder_id TEXT NOT NULL, subject_type TEXT NOT NULL, subject_id TEXT NOT NULL,
  role TEXT NOT NULL, granted_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
  PRIMARY KEY(folder_id, subject_type, subject_id)
);
CREATE TABLE IF NOT EXISTS shared_folder_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL,
  folder_id TEXT NOT NULL, action TEXT NOT NULL, detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_shared_folder_audit_folder ON shared_folder_audit(folder_id, id);
CREATE TRIGGER IF NOT EXISTS shared_folder_audit_no_update BEFORE UPDATE ON shared_folder_audit
BEGIN SELECT RAISE(ABORT, 'shared_folder_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS shared_folder_audit_no_delete BEFORE DELETE ON shared_folder_audit
BEGIN SELECT RAISE(ABORT, 'shared_folder_audit is append-only'); END;
CREATE TABLE IF NOT EXISTS inbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, kind TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', ref_json TEXT NOT NULL DEFAULT '{}',
  actor_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, read_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_inbox_user ON inbox(user_id, id);
CREATE TABLE IF NOT EXISTS shared_access_requests(
  id TEXT PRIMARY KEY, folder_id TEXT NOT NULL, requester_id TEXT NOT NULL,
  role TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
  decided_by TEXT NOT NULL DEFAULT '', decided_role TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, decided_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_shared_req_folder ON shared_access_requests(folder_id, status);
CREATE INDEX IF NOT EXISTS ix_shared_req_requester ON shared_access_requests(requester_id, status);
CREATE TABLE IF NOT EXISTS shared_skills(
  id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(owner_user_id, name)
);
CREATE TABLE IF NOT EXISTS shared_skill_grants(
  skill_id TEXT NOT NULL, subject_type TEXT NOT NULL, subject_id TEXT NOT NULL,
  granted_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
  PRIMARY KEY(skill_id, subject_type, subject_id)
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




def apply_schema(store: StoreBase) -> None:
    """Create tables and apply the idempotent migrations (caller holds write_lock)."""
    self = store  # migrations below keep their original ``self.`` spelling
    self._conn.executescript(SCHEMA)
    # Idempotent migrations (PRAGMA table_info before the ALTER —
    # running boot twice over the same database is a no-op; databases
    # created before the column get it here):
    self._ensure_column("devices", "expires_at", "TEXT")  # §14.1
    self._ensure_column("devices", "client_version", "TEXT")  # paired extension version
    # Multi-satellite: readable identity + hello metadata.
    # Tier B: short access token + rotating refresh (only devices that ask; NULL = permanent
    # token of the old format, which remains valid).
    self._ensure_column("devices", "access_expires_at", "TEXT")
    self._ensure_column("devices", "refresh_hash", "TEXT")
    self._ensure_column("devices", "refresh_expires_at", "TEXT")
    self._ensure_column("devices", "prev_refresh_hash", "TEXT")
    self._ensure_column("devices", "refresh_rotated_at", "TEXT")
    self._ensure_column("devices", "profile", "TEXT")  # interactive|autonomous|observer
    self._ensure_column("pairing_codes", "alias", "TEXT")  # identidade pedida no convite
    self._ensure_column("pairing_codes", "tags_json", "TEXT")
    self._ensure_column("pairing_codes", "make_default", "INTEGER NOT NULL DEFAULT 0")
    # invite status: who consumed it (so the UI closes on the NEW device, not on any connected one)
    self._ensure_column("pairing_codes", "invite_id", "TEXT")
    self._ensure_column("pairing_codes", "consumed_device", "TEXT")
    self._ensure_column("devices", "alias", "TEXT")
    self._ensure_column("devices", "tags_json", "TEXT NOT NULL DEFAULT '[]'")
    self._ensure_column("devices", "is_default", "INTEGER NOT NULL DEFAULT 0")
    self._ensure_column("devices", "os", "TEXT")
    self._ensure_column("devices", "hostname", "TEXT")
    self._ensure_column("devices", "capabilities_json", "TEXT NOT NULL DEFAULT '[]'")
    self._ensure_column("devices", "allowed_roots_json", "TEXT NOT NULL DEFAULT '[]'")
    # local sensors announced by the satellite (name/kind/metric only)
    self._ensure_column("devices", "sensors_json", "TEXT NOT NULL DEFAULT '[]'")
    # modes declared by the satellite (informational: refusal is local to the satellite)
    self._ensure_column("devices", "read_only", "INTEGER NOT NULL DEFAULT 0")
    self._ensure_column("devices", "unattended", "INTEGER NOT NULL DEFAULT 0")
    self._ensure_column("models", "provider_id", "TEXT")  # fase 5
    # 'claude_code' = the host's Claude Code CLI, serving only owner_user_id (whose sign-in it is)
    self._ensure_column("providers", "kind", "TEXT NOT NULL DEFAULT 'openai_compat'")
    self._ensure_column("providers", "owner_user_id", "TEXT")
    # Model capabilities: context window (NULL = unknown)
    # and vision — spawn passes it to the core, the proxy filters images.
    self._ensure_column("models", "context_window", "INTEGER")
    self._ensure_column("models", "vision", "INTEGER NOT NULL DEFAULT 0")
    # per-role chat defaults (plan mode / execution mode); at most one model each
    self._ensure_column("models", "default_plan", "INTEGER NOT NULL DEFAULT 0")
    self._ensure_column("models", "default_execute", "INTEGER NOT NULL DEFAULT 0")
    # NAIE phase 1: reasoning/quality/deployment/routing capabilities
    self._ensure_column("models", "reasoning_levels", "TEXT NOT NULL DEFAULT '[]'")
    self._ensure_column("models", "quality", "TEXT NOT NULL DEFAULT '{}'")
    self._ensure_column("models", "deployment", "TEXT NOT NULL DEFAULT ''")
    self._ensure_column("models", "routing_enabled", "INTEGER NOT NULL DEFAULT 1")
    self._ensure_column("models", "allow_fallback", "INTEGER NOT NULL DEFAULT 1")
    self._ensure_column("models", "cached_input_price", "REAL")
    # last "test tools": 1 = the model called the tool, 0 = ignored it, NULL = not tested
    self._ensure_column("models", "tools_ok", "INTEGER")
    # i18n: UI language chosen by the user (NULL = follow the browser)
    self._ensure_column("users", "language", "TEXT")
    self._ensure_column("usage_events", "strategy", "TEXT NOT NULL DEFAULT ''")
    # NAIE §0.1: who actually served (the logical name stays in `model`)
    self._ensure_column("usage_events", "upstream_model", "TEXT NOT NULL DEFAULT ''")
    self._ensure_column("usage_events", "provider_id", "TEXT NOT NULL DEFAULT ''")
    # Part of input_tokens the provider served from its prompt cache (0 = none or not reported)
    self._ensure_column("usage_events", "cached_input_tokens", "INTEGER NOT NULL DEFAULT 0")
    # Old databases already have session_id (original CREATE); ensure
    # covers those created without the column.
    self._ensure_column("usage_events", "session_id", "TEXT")
    self._ensure_column("providers", "api_key_enc", "TEXT")  # v2.1 §7.5
    # NAIE phase 5: version of the classifier that decided the affinity row
    # ('' = legacy row, predating the pluggable classifier) and the trace
    # of the classifier + shadow comparison in the audit trail.
    self._ensure_column("session_routing_state", "classifier_version", "TEXT NOT NULL DEFAULT ''")
    self._ensure_column("routing_decisions", "classifier", "TEXT")
    self._ensure_column("routing_decisions", "classifier_score", "REAL")
    self._ensure_column("routing_decisions", "classifier_tier", "TEXT")
    self._ensure_column("routing_decisions", "classifier_shadow_tier", "TEXT")
    self._ensure_column("routing_decisions", "classifier_shadow_score", "REAL")
    self._ensure_column("routing_decisions", "affinity_reason", "TEXT")
    self._conn.commit()
