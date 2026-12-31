// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

export type Me = {
  /** "standalone" = single-user Mac app */
  edition?: string;
  id: string;
  /** Idioma da interface gravado na conta (null/ausente = seguir o navegador). */
  language?: string | null;
  email: string;
  role: string;
  plan: string | null;
  quota: {
    unlimited?: boolean;
    consumed_usd?: number;
    allowance_usd?: number;
    week_gate_usd?: number;
    week_spent_usd?: number;
    resets_left?: number;
  };
};

export type SessionInfo = { id: string; title?: string };
export type Msg = { role: "user" | "assistant"; content: string };

/* ── Admin (backoffice) ─────────────────────────────────────────────────── */

/** Row of /admin/users — quota/skills belong to the GROUP; the association comes
 * resolved (group_id/group_name) and there is no per-user knob. */
export type UserRow = {
  id: string;
  email: string;
  role: string;
  status: string;
  group_id: string | null;
  group_name: string | null;
  created_at: string;
};

/** Linha de /admin/groups — quota_monthly_usd null = ilimitado. */
export type GroupRow = {
  id: string;
  name: string;
  quota_monthly_usd: number | null;
  gate_weekly_pct: number;
  resets_per_month: number;
  reset_release_pct: number;
  reset_source: string;
  flags_json: string;
  created_at: string;
};

/** Snapshot de quota (engine) — base do "quota restante" no UserDialog. */
export type QuotaSnapshot = {
  unlimited: boolean;
  period?: string;
  week?: string;
  allowance_usd?: number;
  consumed_usd?: number;
  reserved_usd?: number;
  week_gate_usd?: number;
  week_spent_usd?: number;
  gates?: Record<string, number>;
  resets_used?: number;
  resets_left?: number;
};

export type UsageRow = {
  user_id: string;
  calls: number;
  input_tokens: number | null;
  output_tokens: number | null;
  /** Part of input_tokens read from the prompt cache; absent on an old gateway. */
  cached_input_tokens?: number | null;
  cost_usd: number;
};

export type AuthSessionRow = {
  id: string;
  user_id: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  user_agent: string | null;
};

export type DeviceRow = {
  device_id: string;
  user_id: string;
  name: string | null;
  kind: string | null;
  last_seen: string | null;
  revoked_at: string | null;
};

export type WorkerRow = {
  user_id: string;
  pid: number;
  alive: boolean;
  uds?: string;
  idle_secs: number;
  active_streams?: number;
  load?: {
    runs: { active: number; queued: number };
    index: { pending: number; oldest_s: number };
  } | null;
};

export type InviteRow = {
  token: string;
  email: string;
  plan_id: string | null;
  expires_at: string;
  used_at: string | null;
  created_at: string;
};
