// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Client for the models, providers, strategies and router endpoints
// (/admin/models, /admin/providers, /admin/strategies, /admin/router,
// /api/models, /admin/usage/models) — consumed by the admin screens and the
// composer selector.
//
// Shapes come from routes_models.py: the admin row is the row of the
// `models` table (bools arrive as 0/1 from SQLite, normalized here); the router is
// {default_model, fallback_model, complex_enabled, complex_model}; o seletor
// returns strategies (fixed list) + {name, default} of the enabled
// models visible to the group, with no base_url and no env var name (the value
// never exists on the server). A model with a resolved provider_id inherits
// base_url/api_key_env from the provider (the provider wins over the row).

import { errorMessage, hasKey, t, type I18nKey } from "./i18n";
import { api, ApiError } from "./api";

export type ModelRow = {
  /** LOGICAL name: unique catalog identifier; usage/tracking use it. */
  name: string;
  /** Linked provider: required in v2.1 (null only on gateways lagging
   * behind the migration; the UI asks to pick one). provider_name arrives resolved. */
  provider_id: string | null;
  provider_name: string | null;
  /** Resolved from the provider by GET (informational, not sent in the payload). */
  base_url: string;
  api_key_env: string; // NOME da env var — o valor da chave nunca trafega
  /** Real model name at the provider: what the gateway sends upstream. */
  upstream_model: string;
  input_price: number; // US$ / Mtok
  output_price: number; // US$ / Mtok
  is_default: boolean;
  /** Default model for the chat's plan mode / execute mode (one of each). */
  default_plan: boolean;
  default_execute: boolean;
  enabled: boolean;
  /** Last tool test: false = the endpoint ignores tools; null = not tested. */
  tools_ok: boolean | null;
  /** Context window in tokens (1024–10,000,000); null = unknown. */
  context_window: number | null;
  /** Window the worker uses: the registered one or the one estimated by the core (0 = unknown). */
  context_window_effective: number;
  /** Aceita imagens (GET devolve 0/1 — normalizado). */
  vision: boolean;
  /** Accepted reasoning levels ([] = not a reasoning model). */
  reasoning_levels: ReasoningLevel[];
  /** Scores 0..1 per axis; missing key = not evaluated. */
  quality: ModelQuality;
  /** "" = automatic (derived from the provider); deployment_effective is the real value. */
  deployment: Deployment;
  deployment_effective: DeploymentKind;
  routing_enabled: boolean;
  allow_fallback: boolean;
  /** US$/Mtok of cached input; null = unknown (never 0). */
  cached_input_price: number | null;
  updated_at: string | null;
};

export type ReasoningLevel = "low" | "medium" | "high" | "max";
export const REASONING_LEVELS: ReasoningLevel[] = ["low", "medium", "high", "max"];
export type QualityAxis = "coding" | "reasoning" | "writing" | "general";
export const QUALITY_AXES: QualityAxis[] = ["coding", "reasoning", "writing", "general"];
export type ModelQuality = Partial<Record<QualityAxis, number>>;
export type DeploymentKind = "local" | "cloud" | "private";
export type Deployment = "" | DeploymentKind;

export type ModelPayload = {
  name: string;
  /** Required (422 without it): every model lives under a provider; base_url and the
   * key come from it, not from the payload. */
  provider_id: string;
  upstream_model: string;
  input_price: number;
  output_price: number;
  is_default: boolean;
  default_plan?: boolean;
  default_execute?: boolean;
  enabled: boolean;
  /** Omitido/null = desconhecida. */
  context_window?: number | null;
  vision?: boolean;
  reasoning_levels?: ReasoningLevel[];
  quality?: ModelQuality;
  deployment?: Deployment;
  routing_enabled?: boolean;
  allow_fallback?: boolean;
  /** Omitido/null = desconhecido. */
  cached_input_price?: number | null;
};

/** Partial PATCH: missing field = keep. The server only validates the provider
 * (exists + enabled) when provider_id CHANGES. `name` renames the
 * LOGICAL name; upstream_model re-points while keeping the name (§7.5). */
export type ModelPatch = {
  provider_id?: string;
  upstream_model?: string;
  name?: string;
  input_price?: number;
  output_price?: number;
  is_default?: boolean;
  default_plan?: boolean;
  default_execute?: boolean;
  enabled?: boolean;
  /** Explicit null clears (back to "unknown"); missing keeps. */
  context_window?: number | null;
  vision?: boolean;
  reasoning_levels?: ReasoningLevel[];
  quality?: ModelQuality;
  deployment?: Deployment;
  routing_enabled?: boolean;
  allow_fallback?: boolean;
  /** Explicit null clears (back to "unknown"); missing keeps. */
  cached_input_price?: number | null;
};

export type RouterConfig = {
  default_model: string | null;
  fallback_model: string | null;
  complex_enabled: boolean;
  complex_model: string | null;
};

export type UserModel = {
  name: string;
  default: boolean;
  /** Default for plan / execute mode (missing on old gateways = false). */
  default_plan?: boolean;
  default_execute?: boolean;
  /** false = the last tool test showed that this model ignores tools. */
  tools_ok?: boolean | null;
  /** Reasoning levels, if the gateway advertises them ([] = unsupported; missing = unknown). */
  reasoning_levels?: string[];
};

/* ---- normalization (SQLite 0/1 -> real boolean) -------------------------- */

function asBool(v: unknown): boolean {
  return v === true || v === 1 || v === "1";
}

/** Colunas JSON podem chegar como string — parse defensivo. */
function parseJson(v: unknown): unknown {
  if (typeof v !== "string") return v;
  try {
    return JSON.parse(v);
  } catch {
    return null;
  }
}

function normalizeLevels(v: unknown): ReasoningLevel[] {
  const raw = parseJson(v);
  if (!Array.isArray(raw)) return [];
  return REASONING_LEVELS.filter((l) => raw.includes(l));
}

function normalizeQuality(v: unknown): ModelQuality {
  const raw = parseJson(v);
  const out: ModelQuality = {};
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    for (const ax of QUALITY_AXES) {
      const n = (raw as Record<string, unknown>)[ax];
      if (typeof n === "number" && Number.isFinite(n)) out[ax] = Math.min(1, Math.max(0, n));
    }
  }
  return out;
}

function asDeploymentKind(v: unknown): DeploymentKind | null {
  return v === "local" || v === "cloud" || v === "private" ? v : null;
}

function normalizeModel(row: Record<string, unknown>): ModelRow {
  return {
    name: String(row.name ?? ""),
    provider_id: typeof row.provider_id === "string" ? row.provider_id : null,
    provider_name: typeof row.provider_name === "string" ? row.provider_name : null,
    base_url: String(row.base_url ?? ""),
    api_key_env: String(row.api_key_env ?? ""),
    upstream_model: String(row.upstream_model ?? ""),
    input_price: Number(row.input_price ?? 0),
    output_price: Number(row.output_price ?? 0),
    is_default: asBool(row.is_default),
    default_plan: asBool(row.default_plan),
    default_execute: asBool(row.default_execute),
    enabled: asBool(row.enabled),
    tools_ok: typeof row.tools_ok === "boolean" ? row.tools_ok : null,
    context_window:
      typeof row.context_window === "number" && Number.isFinite(row.context_window)
        ? row.context_window
        : null,
    context_window_effective: Number(row.context_window_effective ?? row.context_window ?? 0) || 0,
    vision: asBool(row.vision),
    reasoning_levels: normalizeLevels(row.reasoning_levels),
    quality: normalizeQuality(row.quality),
    deployment: asDeploymentKind(row.deployment) ?? "",
    deployment_effective:
      asDeploymentKind(row.deployment_effective) ?? asDeploymentKind(row.deployment) ?? "cloud",
    routing_enabled: row.routing_enabled === undefined || row.routing_enabled === null ? true : asBool(row.routing_enabled),
    allow_fallback: row.allow_fallback === undefined || row.allow_fallback === null ? true : asBool(row.allow_fallback),
    cached_input_price:
      typeof row.cached_input_price === "number" && Number.isFinite(row.cached_input_price)
        ? row.cached_input_price
        : null,
    updated_at: typeof row.updated_at === "string" ? row.updated_at : null,
  };
}

/** Sends one dummy tool to the model and reports whether it called it (costs a few tokens). */
export async function testModelTools(name: string): Promise<boolean> {
  const r = await api<{ tools_ok: boolean }>("POST", `/admin/models/${encodeURIComponent(name)}/test-tools`);
  return r.tools_ok;
}

/* ---- value suggestion (external catalog) ---------------------------------- */

export type SuggestMatch = {
  source: string;
  id: string;
  name: string;
  /** 0..1 */
  score: number;
  context_window: number | null;
  input_price: number | null;
  output_price: number | null;
  cached_input_price: number | null;
  vision: boolean | null;
  reasoning_levels: ReasoningLevel[];
  open_weight: boolean | null;
};

export type SuggestResult = {
  matches: SuggestMatch[];
  fetched_at: string | null;
  stale: boolean;
  /** "disabled" | "offline" | "upstream_error" | outro texto; null = ok. */
  error: string | null;
};

function numOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null;
}

/** GET /admin/models/suggest — 404/405 (gateway antigo) sobem como ApiError. */
export async function suggestModelValues(q: string, limit = 5): Promise<SuggestResult> {
  const data = await api<Record<string, unknown>>(
    "GET",
    `/admin/models/suggest?q=${encodeURIComponent(q)}&limit=${limit}`,
  );
  const raw = Array.isArray(data?.matches) ? (data.matches as unknown[]) : [];
  const matches: SuggestMatch[] = [];
  for (const r of raw) {
    if (!r || typeof r !== "object") continue;
    const m = r as Record<string, unknown>;
    const id = typeof m.id === "string" ? m.id : "";
    const name = typeof m.name === "string" && m.name ? m.name : id;
    if (!id && !name) continue;
    matches.push({
      source: typeof m.source === "string" ? m.source : "",
      id,
      name,
      score: Math.min(1, Math.max(0, Number(m.score) || 0)),
      context_window: numOrNull(m.context_window),
      input_price: numOrNull(m.input_price),
      output_price: numOrNull(m.output_price),
      cached_input_price: numOrNull(m.cached_input_price),
      vision: typeof m.vision === "boolean" ? m.vision : m.vision == null ? null : asBool(m.vision),
      reasoning_levels: normalizeLevels(m.reasoning_levels),
      open_weight: typeof m.open_weight === "boolean" ? m.open_weight : null,
    });
  }
  return {
    matches: matches.slice(0, limit),
    fetched_at: typeof data?.fetched_at === "string" ? data.fetched_at : null,
    stale: data?.stale === true,
    error: typeof data?.error === "string" && data.error ? data.error : null,
  };
}

/* ---- chamadas ------------------------------------------------------------- */

export async function listAdminModels(): Promise<ModelRow[]> {
  const rows = await api<Record<string, unknown>[]>("GET", "/admin/models");
  return (Array.isArray(rows) ? rows : []).map(normalizeModel);
}

export async function createModel(payload: ModelPayload): Promise<ModelRow> {
  return normalizeModel((await api<Record<string, unknown>>("POST", "/admin/models", payload)) ?? {});
}

export async function patchModel(name: string, patch: ModelPatch): Promise<ModelRow> {
  return normalizeModel(
    (await api<Record<string, unknown>>(
      "PATCH",
      `/admin/models/${encodeURIComponent(name)}`,
      patch,
    )) ?? {},
  );
}

export async function deleteModel(name: string): Promise<void> {
  await api("DELETE", `/admin/models/${encodeURIComponent(name)}`);
}

export async function getRouter(): Promise<RouterConfig> {
  const cfg = (await api<Record<string, unknown>>("GET", "/admin/router")) ?? {};
  return {
    default_model: typeof cfg.default_model === "string" ? cfg.default_model : null,
    fallback_model: typeof cfg.fallback_model === "string" ? cfg.fallback_model : null,
    complex_enabled: asBool(cfg.complex_enabled),
    complex_model: typeof cfg.complex_model === "string" ? cfg.complex_model : null,
  };
}

export async function putRouter(cfg: RouterConfig): Promise<RouterConfig> {
  const out = (await api<Record<string, unknown>>("PUT", "/admin/router", cfg)) ?? {};
  return {
    default_model: typeof out.default_model === "string" ? out.default_model : null,
    fallback_model: typeof out.fallback_model === "string" ? out.fallback_model : null,
    complex_enabled: asBool(out.complex_enabled),
    complex_model: typeof out.complex_model === "string" ? out.complex_model : null,
  };
}

/** Chat selector catalog: GET /api/models: fixed list of strategies
 * + {name, default} of the enabled models visible to the group. On gateways
 * without the updated route, `strategies` comes back empty (the selector falls back to the
 * cinco fixas). */
export type ModelCatalog = {
  strategies: string[];
  models: UserModel[];
  /** Strategies with no usable model (the selector disables them). */
  unconfigured?: string[];
};

export async function listModelCatalog(): Promise<ModelCatalog> {
  const data = await api<{
    strategies?: unknown;
    models?: {
      name: unknown;
      default: unknown;
      default_plan?: unknown;
      default_execute?: unknown;
      tools_ok?: unknown;
      reasoning_levels?: unknown;
    }[];
    unconfigured?: unknown;
  }>("GET", "/api/models");
  return {
    unconfigured: Array.isArray(data.unconfigured)
      ? data.unconfigured.filter((s): s is string => typeof s === "string")
      : [],
    strategies: Array.isArray(data.strategies)
      ? data.strategies.filter((s): s is string => typeof s === "string")
      : [],
    models: (Array.isArray(data.models) ? data.models : []).map((m) => ({
      name: String(m.name ?? ""),
      default: Boolean(m.default),
      default_plan: Boolean(m.default_plan),
      default_execute: Boolean(m.default_execute),
      tools_ok: typeof m.tools_ok === "boolean" ? m.tools_ok : null,
      ...(Array.isArray(m.reasoning_levels)
        ? { reasoning_levels: m.reasoning_levels.filter((x): x is string => typeof x === "string") }
        : {}),
    })),
  };
}

/* ---- strategies ("Models by type") --------------------------------------- */
//
// The automatic strategy lives in router_config (complexity heuristic);
// the explicit ones (economy/balanced/performance/local) live in the
// model_strategies. The UI presents the two sources as ONE table.

export type StrategyId = "automatic" | "economy" | "balanced" | "performance" | "local";

/** Canonical order: admin table and selector menu. */
export const ALL_STRATEGIES: StrategyId[] = [
  "automatic",
  "economy",
  "balanced",
  "performance",
  "local",
];

const STRATEGY_LABEL_KEYS: Record<StrategyId, I18nKey> = {
  automatic: "api.strategy.automatic",
  economy: "api.strategy.economy",
  balanced: "api.strategy.balanced",
  performance: "api.strategy.performance",
  local: "api.strategy.local",
};

/** Strategy label in the current language (unknown id comes back as is). */
export function strategyLabel(id: string): string {
  const key = (STRATEGY_LABEL_KEYS as Record<string, I18nKey | undefined>)[id];
  return key ? t(key) : id;
}

const STRATEGY_HELP_KEYS: Record<StrategyId, I18nKey> = {
  automatic: "api.strategy.automatic.help",
  economy: "api.strategy.economy.help",
  balanced: "api.strategy.balanced.help",
  performance: "api.strategy.performance.help",
  local: "api.strategy.local.help",
};

/** Fixed note in each strategy's dialog (owner-provided texts); "" for unknown id. */
export function strategyHelp(id: string): string {
  const key = (STRATEGY_HELP_KEYS as Record<string, I18nKey | undefined>)[id];
  return key ? t(key) : "";
}

/** Value the strategy takes in the chat selector/payload
 * ("auto" | "strategy:<id>") — the gateway resolves the model string. */
export function strategyPickerValue(id: StrategyId): string {
  return id === "automatic" ? "auto" : `strategy:${id}`;
}

/** Unified table row: automatic: source router_config (with the complex
 * fields, no status); explicit: model/fallback + status. */
export type StrategyRow = {
  id: string;
  model: string | null;
  fallback: string | null;
  /** Only exists on automatic (null on explicit ones). */
  complex_enabled: boolean | null;
  complex_model: string | null;
  /** "router_config" on automatic; null on explicit ones. */
  source: string | null;
  /** "configured" | "missing" — null on automatic (the UI derives it from the model). */
  status: "configured" | "missing" | null;
  /** "pinned" (fixed admin model) | "policy" (the gateway chooses by policy) |
   * "unconfigured" (no eligible candidate). Missing on old servers. */
  mode: "pinned" | "policy" | "unconfigured" | null;
  /** Model the policy would pick on a neutral turn ("policy" mode only). */
  preview_model: string | null;
};

function normalizeStrategy(row: Record<string, unknown>): StrategyRow {
  return {
    id: String(row.id ?? ""),
    model: typeof row.model === "string" ? row.model : null,
    fallback: typeof row.fallback === "string" ? row.fallback : null,
    complex_enabled:
      row.complex_enabled === undefined || row.complex_enabled === null
        ? null
        : asBool(row.complex_enabled),
    complex_model: typeof row.complex_model === "string" ? row.complex_model : null,
    source: typeof row.source === "string" ? row.source : null,
    status:
      row.status === "configured" || row.status === "missing" ? (row.status as StrategyRow["status"]) : null,
    mode:
      row.mode === "pinned" || row.mode === "policy" || row.mode === "unconfigured"
        ? (row.mode as StrategyRow["mode"])
        : null,
    preview_model: typeof row.preview_model === "string" ? row.preview_model : null,
  };
}

export async function listStrategies(): Promise<StrategyRow[]> {
  const data = await api<{ strategies?: Record<string, unknown>[] }>("GET", "/admin/strategies");
  return (Array.isArray(data.strategies) ? data.strategies : []).map(normalizeStrategy);
}

/** Configures an explicit strategy: model and fallback must exist,
 * be enabled and (on local) belong to a local provider. Automatic
 * does NOT go through here (PUT /admin/strategies/automatic returns 400): use
 * putRouter. */
export async function putStrategy(
  id: string,
  body: { model: string; fallback: string | null },
): Promise<StrategyRow> {
  return normalizeStrategy(
    (await api<Record<string, unknown>>(
      "PUT",
      `/admin/strategies/${encodeURIComponent(id)}`,
      body,
    )) ?? {},
  );
}

/* ---- provedores ----------------------------------------------------------- */
//
// Where the deployment's base URL and API key live. The key is
// encrypted on the server (Fernet) and NEVER comes back on read: GET only
// returns `has_key`. `api_key_env` is a legacy fallback (used when there is no
// configured key). Linked models inherit its values; deleting a
// provider referenced by models returns 409 provider_in_use.

/** "claude_code" = the Claude Code CLI on the gateway host, on its owner's sign-in. */
export type ProviderKind = "openai_compat" | "claude_code";

export type ProviderRow = {
  id: string;
  kind: ProviderKind;
  name: string;
  base_url: string;
  api_key_env: string; // NOME da env var — o valor da chave nunca trafega
  /** Local/private provider: input for the "Local only" restriction. */
  local: boolean;
  enabled: boolean;
  updated_at: string | null;
  /** An encrypted key exists on the server; the key itself NEVER comes back. */
  has_key: boolean;
};

export type ProviderPayload = {
  name: string;
  base_url?: string;
  api_key_env?: string;
  local: boolean;
  enabled: boolean;
};

/** POST/PATCH provider body: `api_key` is optional: null/missing does not
 * change the existing key; "" removes it. The value only travels on write and
 * stays encrypted on the server. */
export type ProviderWrite = ProviderPayload & { api_key?: string | null; kind?: ProviderKind };

function normalizeProvider(row: Record<string, unknown>): ProviderRow {
  return {
    id: String(row.id ?? ""),
    kind: row.kind === "claude_code" ? "claude_code" : "openai_compat",
    name: String(row.name ?? ""),
    base_url: String(row.base_url ?? ""),
    api_key_env: String(row.api_key_env ?? ""),
    local: asBool(row.local),
    enabled: asBool(row.enabled),
    updated_at: typeof row.updated_at === "string" ? row.updated_at : null,
    has_key: asBool(row.has_key),
  };
}

export async function listAdminProviders(): Promise<ProviderRow[]> {
  const rows = await api<Record<string, unknown>[]>("GET", "/admin/providers");
  return (Array.isArray(rows) ? rows : []).map(normalizeProvider);
}

/** Claude Code on the gateway host (no account data ever comes back). */
export type ClaudeCodeStatus = {
  installed: boolean;
  version: string | null;
  logged_in: boolean;
  auth_method: string | null;
  subscription: string | null;
};

export async function getClaudeCodeStatus(): Promise<ClaudeCodeStatus> {
  return await api<ClaudeCodeStatus>("GET", "/admin/providers/claude-code/status");
}

export async function createProvider(payload: ProviderWrite): Promise<ProviderRow> {
  return normalizeProvider((await api<Record<string, unknown>>("POST", "/admin/providers", payload)) ?? {});
}

export async function patchProvider(id: string, patch: Partial<ProviderWrite>): Promise<ProviderRow> {
  return normalizeProvider(
    (await api<Record<string, unknown>>(
      "PATCH",
      `/admin/providers/${encodeURIComponent(id)}`,
      patch,
    )) ?? {},
  );
}

export async function deleteProvider(id: string): Promise<void> {
  await api("DELETE", `/admin/providers/${encodeURIComponent(id)}`);
}

/** Provider model list, fetched SERVER-SIDE with its key
 * (POST /admin/providers/{id}/probe-models) — the key never reaches the browser.
 * 503 provider_unreachable (network) / upstream_error (invalid-key hint
 * on upstream 401/403) / 422 without base_url. */
export async function probeProviderModels(id: string): Promise<string[]> {
  return (await probeProviderDetails(id)).models;
}

/** Probe + detalhes por modelo (`details[modelId].context_length`, quando o
 * provider reports it), used to prefill the context window. */
export type ProbeResult = {
  models: string[];
  details: Record<
    string,
    { context_length?: number; input_price?: number; output_price?: number }
  >;
};

export async function probeProviderDetails(id: string): Promise<ProbeResult> {
  const data = await api<{ models?: unknown; details?: unknown }>(
    "POST",
    `/admin/providers/${encodeURIComponent(id)}/probe-models`,
  );
  const models = Array.isArray(data.models)
    ? data.models.filter((m): m is string => typeof m === "string")
    : [];
  const details: ProbeResult["details"] = {};
  if (data.details && typeof data.details === "object") {
    for (const [k, v] of Object.entries(data.details as Record<string, unknown>)) {
      const raw = (v ?? {}) as Record<string, unknown>;
      const num = (x: unknown) => (typeof x === "number" && Number.isFinite(x) ? x : undefined);
      const d = {
        context_length: num(raw.context_length),
        input_price: num(raw.input_price),
        output_price: num(raw.output_price),
      };
      if (Object.values(d).some((x) => x !== undefined)) {
        details[k] = Object.fromEntries(Object.entries(d).filter(([, x]) => x !== undefined));
      }
    }
  }
  return { models, details };
}

/* ---- usage per model x strategy ------------------------------------------- */

export type ModelUsageRow = {
  model: string;
  /** "" = direct model choice (no strategy); "automatic" = routed
   * by the heuristic; otherwise the strategy id. */
  strategy: string;
  calls: number;
  input_tokens: number | null;
  output_tokens: number | null;
  /** Part of input_tokens read from the prompt cache (0 on an old gateway). */
  cached_input_tokens: number;
  cost_usd: number;
};

export async function listUsageByModel(): Promise<ModelUsageRow[]> {
  const data = await api<{ rows?: Record<string, unknown>[] }>("GET", "/admin/usage/models");
  return (Array.isArray(data.rows) ? data.rows : []).map((r) => ({
    model: String(r.model ?? ""),
    strategy: typeof r.strategy === "string" ? r.strategy : "",
    calls: Number(r.calls ?? 0),
    input_tokens: typeof r.input_tokens === "number" ? r.input_tokens : null,
    output_tokens: typeof r.output_tokens === "number" ? r.output_tokens : null,
    cached_input_tokens: Number(r.cached_input_tokens ?? 0),
    cost_usd: Number(r.cost_usd ?? 0),
  }));
}

/* ---- erros ---------------------------------------------------------------- */
//
// Two families arrive as ApiError: FastAPI HTTPException (body
// {detail: "…"}) and the proxy JSON ({error: {code, message}}). We translate
// the known reasons, especially the active-default 409s, whose server
// text is what the UI should show.

export function describeModelError(e: unknown): string {
  if (!(e instanceof ApiError)) return errorMessage(e);
  const body = (e.body ?? {}) as Record<string, unknown>;
  const detail = typeof body.detail === "string" ? body.detail : "";
  const proxy = body.error as { code?: string; message?: string } | undefined;
  const code = proxy?.code ?? "";

  // Preferred: stable server `code` -> text in the user's language.
  const direct = typeof body.code === "string" ? body.code : "";
  if (direct && hasKey(`err.${direct}`)) {
    return t(`err.${direct}` as I18nKey, (body.params ?? {}) as Record<string, string | number>);
  }
  if (code && hasKey(`err.${code}`)) return t(`err.${code}` as I18nKey);
  // Below: old gateways, without `code`: matched by text (legacy; remove later).
  // Only the MATCHING is by server text; what is shown is always `err.*`/`api.err.*`.

  if (detail.includes("default") && detail.includes("promote another model")) return t("err.default_active");
  if (detail.toLowerCase().includes("provider") && detail.includes("already exists")) return t("err.provider_exists");
  if (detail.includes("already exists")) return t("err.model_exists");
  if (detail.includes("reserved")) return t("err.name_reserved", { name: "auto" });
  if (detail.includes("model is disabled")) return t("err.model_disabled");
  if (detail.includes("no such model")) return t("err.model_not_found");
  if (code === "provider_in_use") return t("err.provider_in_use");
  if (code === "model_not_allowed") return t("err.model_not_allowed");
  if (code === "unknown_model") return t("err.unknown_model");
  if (code === "quota_exceeded") return t("err.quota");
  if (code === "upstream_error") return t("api.err.modelUpstream");
  if (e.status === 422) {
    // FastAPI: detail = [{loc: ["body", "campo"], msg}] — names the fields.
    const raw = (body as { detail?: unknown }).detail;
    const fields = Array.isArray(raw)
      ? [...new Set(raw.map((d) => (Array.isArray(d?.loc) ? String(d.loc[d.loc.length - 1]) : "")).filter(Boolean))]
      : [];
    return fields.length
      ? t("api.err.invalidFields", { fields: fields.join(", ") })
      : t("api.err.invalidData");
  }
  if (e.status === 404) return t("api.err.modelNotFound");
  return detail || proxy?.message || errorMessage(e);
}

/** Errors of POST /admin/providers/{id}/probe-models — the contract reason
 * comes in the body (provider_unreachable = network; upstream_error with an
 * invalid-key hint on upstream 401/403; 422 = provider without base_url). The
 * server message takes priority; the texts below are the fallback
 * when it does not arrive. */
export function describeProbeError(e: unknown): string {
  if (!(e instanceof ApiError)) return errorMessage(e);
  const body = (e.body ?? {}) as Record<string, unknown>;
  const detail = typeof body.detail === "string" ? body.detail : "";
  const proxy = body.error as { code?: string; message?: string } | undefined;
  const code = proxy?.code ?? "";
  const serverMsg = proxy?.message || detail;
  if (code === "upstream_error") {
    return serverMsg || t("api.err.probeRefused");
  }
  if (code === "provider_unreachable" || e.status === 502 || e.status === 503) {
    return serverMsg || t("api.err.probeUnreachable");
  }
  if (e.status === 422) {
    return serverMsg || t("api.err.probeNoBaseUrl");
  }
  if (e.status === 404) return t("err.provider_not_found");
  return serverMsg || t("api.err.probeFailed");
}

/** Errors of PUT /admin/strategies/{id}: 400 rejects the configuration (model/
 * fallback nonexistent/disabled, or automatic itself, which only accepts
 * PUT /admin/router); 409 with "local provider" is the restriction of the
 * Somente local (modelo/fallback de nuvem). */
export function describeStrategyModelError(e: unknown): string {
  if (e instanceof ApiError) {
    const detail = ((e.body ?? {}) as Record<string, unknown>).detail;
    const text = typeof detail === "string" ? detail : "";
    if (e.status === 409 && text.includes("local provider")) {
      const name = text.split(":").pop()?.trim();
      const strategy = strategyLabel("local");
      return name
        ? t("api.err.notLocalNamed", { name, strategy })
        : t("api.err.notLocal", { strategy });
    }
    if (e.status === 400) {
      return t("api.err.strategyRefused");
    }
  }
  return describeModelError(e);
}

// Errors when SENDING chat with an explicit model (the proxy responds before
// the stream starts: the SSE request fails with these statuses). Returns null
// when the error is not about model selection (the caller keeps the previous
// de antes, ex.: banner de quota).
const SEND_MODEL_STATUS: Record<number, I18nKey> = {
  402: "api.send.quota",
  403: "api.send.forbidden",
  404: "api.send.gone",
  502: "api.send.unreachable",
};

/** Proxy error body on the send path: the SSE ApiError carries the
 * raw resp.text() (non-JSON becomes text): tolerant parse to find
 * {error:{code,message}}. */
function proxyErrorOf(body: unknown): { code: string; message: string } {
  let obj: unknown = body;
  if (typeof body === "string") {
    try {
      obj = JSON.parse(body);
    } catch {
      return { code: "", message: "" };
    }
  }
  const proxy = (obj as { error?: { code?: unknown; message?: unknown } } | null)?.error;
  return {
    code: typeof proxy?.code === "string" ? proxy.code : "",
    message: typeof proxy?.message === "string" ? proxy.message : "",
  };
}

/** 503 strategy_unconfigured: the chosen strategy has no valid
 * configuration (e.g. Local only without a local-provider model). Clear message
 * in the chat banner: the user knows it is an admin setup issue, not a
 * transient failure. Only applies when the code is exactly this: a 503 from another
 * cause keeps the caller's generic behavior. */
function describeStrategyUnconfigured(body: unknown): string | null {
  const { code, message } = proxyErrorOf(body);
  if (code !== "strategy_unconfigured") return null;
  return message || t("api.send.strategyUnconfigured");
}

export function describeSendModelError(e: unknown): string | null {
  if (!(e instanceof ApiError)) return null;
  if (e.status === 503) return describeStrategyUnconfigured(e.body);
  const key = SEND_MODEL_STATUS[e.status];
  return key ? t(key) : null;
}
