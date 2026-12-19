// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Cliente dos endpoints de modelos, provedores, estratégias e router
// (/admin/models, /admin/providers, /admin/strategies, /admin/router,
// /api/models, /admin/usage/models) — consumido pelas telas de admin e pelo
// seletor do composer.
//
// Shapes vêm de routes_models.py: a linha do admin é a row da tabela
// `models` (bools chegam como 0/1 do SQLite — normalizados aqui); o router é
// {default_model, fallback_model, complex_enabled, complex_model}; o seletor
// do usuário devolve estratégias (lista fixa) + {name, default} dos modelos
// habilitados visíveis ao grupo — sem base_url, sem nome de env var (o valor
// nunca existe no server). Um modelo com provider_id resolvido herda
// base_url/api_key_env do provedor (o provedor vence sobre a linha).

import { errorMessage, hasKey, t, type I18nKey } from "./i18n";
import { api, ApiError } from "./api";

export type ModelRow = {
  /** Nome LÓGICO — identificador único do catálogo; usage/tracking usam ele. */
  name: string;
  /** Provedor ligado — obrigatório no v2.1 (null só em gateways atrasados
   * na migração; a UI pede para escolher). provider_name vem resolvido. */
  provider_id: string | null;
  provider_name: string | null;
  /** Resolvidos do provedor pelo GET (informativos — não vão no payload). */
  base_url: string;
  api_key_env: string; // NOME da env var — o valor da chave nunca trafega
  /** Nome real do modelo no provedor — o que o gateway envia ao upstream. */
  upstream_model: string;
  input_price: number; // US$ / Mtok
  output_price: number; // US$ / Mtok
  is_default: boolean;
  /** Modelo padrão do modo plano / do modo execução do chat (um de cada). */
  default_plan: boolean;
  default_execute: boolean;
  enabled: boolean;
  /** Janela de contexto em tokens (1024–10.000.000); null = desconhecida. */
  context_window: number | null;
  /** Janela que o worker usa: a cadastrada ou a estimada pelo core (0 = desconhecida). */
  context_window_effective: number;
  /** Aceita imagens (GET devolve 0/1 — normalizado). */
  vision: boolean;
  /** Níveis de raciocínio aceitos ([] = não é modelo de raciocínio). */
  reasoning_levels: ReasoningLevel[];
  /** Notas 0..1 por eixo; chave ausente = não avaliado. */
  quality: ModelQuality;
  /** "" = automático (derivado do provedor); deployment_effective é o valor real. */
  deployment: Deployment;
  deployment_effective: DeploymentKind;
  routing_enabled: boolean;
  allow_fallback: boolean;
  /** US$/Mtok de entrada em cache; null = desconhecido (nunca 0). */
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
  /** Obrigatório (422 sem) — todo modelo vive num provedor; base_url e a
   * chave saem dele, não do payload. */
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

/** PATCH parcial — campo ausente = mantém. O servidor só valida o provedor
 * (existe + habilitado) quando provider_id MUDA. `name` é o renome do nome
 * LÓGICO; upstream_model re-aponta mantendo o nome (§7.5). */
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
  /** null explícito limpa (volta a "desconhecida"); ausente mantém. */
  context_window?: number | null;
  vision?: boolean;
  reasoning_levels?: ReasoningLevel[];
  quality?: ModelQuality;
  deployment?: Deployment;
  routing_enabled?: boolean;
  allow_fallback?: boolean;
  /** null explícito limpa (volta a "desconhecido"); ausente mantém. */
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
  /** Padrão do modo plano / execução (ausente em gateways antigos = false). */
  default_plan?: boolean;
  default_execute?: boolean;
  /** Níveis de raciocínio, se o gateway os anuncia ([] = não suporta; ausente = desconhecido). */
  reasoning_levels?: string[];
};

/* ---- normalização (0/1 do SQLite → boolean de verdade) ------------------- */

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

/* ---- sugestão de valores (catálogo externo) ------------------------------- */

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

/** Catálogo do seletor do chat — GET /api/models: lista fixa de estratégias
 * + {name, default} dos modelos habilitados visíveis ao grupo. Em gateways
 * sem a rota atualizada, `strategies` vem vazio (o seletor degrada para as
 * cinco fixas). */
export type ModelCatalog = {
  strategies: string[];
  models: UserModel[];
  /** Estratégias sem modelo utilizável (o seletor as desabilita). */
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
      ...(Array.isArray(m.reasoning_levels)
        ? { reasoning_levels: m.reasoning_levels.filter((x): x is string => typeof x === "string") }
        : {}),
    })),
  };
}

/* ---- estratégias ("Modelos por tipo") ------------------------------------- */
//
// A estratégia automatic vive no router_config (heurística de complexidade);
// as explícitas (economy/balanced/performance/local) vivem na tabela
// model_strategies. A UI apresenta as duas fontes como UMA tabela.

export type StrategyId = "automatic" | "economy" | "balanced" | "performance" | "local";

/** Ordem canônica — tabela do admin e menu do seletor. */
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

/** Rótulo da estratégia no idioma corrente (id desconhecido volta como veio). */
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

/** Nota fixa do diálogo de cada estratégia (textos do owner); "" para id desconhecido. */
export function strategyHelp(id: string): string {
  const key = (STRATEGY_HELP_KEYS as Record<string, I18nKey | undefined>)[id];
  return key ? t(key) : "";
}

/** Valor que a estratégia ocupa no seletor/payload do chat
 * ("auto" | "strategy:<id>") — o gateway resolve a string do model. */
export function strategyPickerValue(id: StrategyId): string {
  return id === "automatic" ? "auto" : `strategy:${id}`;
}

/** Linha unificada da tabela — automatic: fonte router_config (com os campos
 * do complexo, sem status); explícitas: model/fallback + status. */
export type StrategyRow = {
  id: string;
  model: string | null;
  fallback: string | null;
  /** Só existe na automatic (null nas explícitas). */
  complex_enabled: boolean | null;
  complex_model: string | null;
  /** "router_config" na automatic; null nas explícitas. */
  source: string | null;
  /** "configured" | "missing" — null na automatic (a UI deriva do model). */
  status: "configured" | "missing" | null;
  /** "pinned" (modelo fixo do admin) | "policy" (o gateway escolhe por política) |
   * "unconfigured" (nenhum candidato elegível). Ausente em servidores antigos. */
  mode: "pinned" | "policy" | "unconfigured" | null;
  /** Modelo que a política escolheria num turno neutro (só no modo "policy"). */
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

/** Configura uma estratégia explícita — modelo e fallback têm que existir,
 * estar habilitados e (na local) pertencer a provedor local. A automatic
 * NÃO passa por aqui (PUT /admin/strategies/automatic responde 400): use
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
// Onde vivem a base URL e a chave de API do deployment. A chave é
// criptografada no servidor (Fernet) e NUNCA volta em leitura — o GET só
// traz `has_key`. `api_key_env` é fallback legado (usado quando não há
// chave configurada). Modelos ligados herdam os valores dele; excluir
// provedor referenciado por modelos responde 409 provider_in_use.

export type ProviderRow = {
  id: string;
  name: string;
  base_url: string;
  api_key_env: string; // NOME da env var — o valor da chave nunca trafega
  /** Provedor local/privado — insumo da restrição "Somente local". */
  local: boolean;
  enabled: boolean;
  updated_at: string | null;
  /** Há chave criptografada no servidor — a chave em si NUNCA volta. */
  has_key: boolean;
};

export type ProviderPayload = {
  name: string;
  base_url: string;
  api_key_env: string;
  local: boolean;
  enabled: boolean;
};

/** Corpo de POST/PATCH provider — `api_key` opcional: null/ausente não
 * altera a chave existente; "" remove. O valor só trafega na escrita e
 * fica criptografado no servidor. */
export type ProviderWrite = ProviderPayload & { api_key?: string | null };

function normalizeProvider(row: Record<string, unknown>): ProviderRow {
  return {
    id: String(row.id ?? ""),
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

/** Lista de modelos do provedor, buscada SERVER-SIDE com a chave dele
 * (POST /admin/providers/{id}/probe-models) — a chave nunca vai ao browser.
 * 502 provider_unreachable (rede) / upstream_error (hint de chave inválida
 * no 401/403 upstream) / 422 sem base_url. */
export async function probeProviderModels(id: string): Promise<string[]> {
  return (await probeProviderDetails(id)).models;
}

/** Probe + detalhes por modelo (`details[modelId].context_length`, quando o
 * provedor informa) — para pré-preencher a janela de contexto. */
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

/* ---- uso por modelo × estratégia ------------------------------------------ */

export type ModelUsageRow = {
  model: string;
  /** "" = escolha direta de modelo (sem estratégia); "automatic" = roteado
   * pela heurística; senão o id da estratégia. */
  strategy: string;
  calls: number;
  input_tokens: number | null;
  output_tokens: number | null;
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
    cost_usd: Number(r.cost_usd ?? 0),
  }));
}

/* ---- erros ---------------------------------------------------------------- */
//
// Duas famílias chegam como ApiError: HTTPException do FastAPI (body
// {detail: "…"}) e o JSON do proxy ({error: {code, message}}). Traduzimos
// os motivos conhecidos — em especial os 409 de default ativo, cujo texto
// do servidor é o que a UI deve mostrar.

export function describeModelError(e: unknown): string {
  if (!(e instanceof ApiError)) return errorMessage(e);
  const body = (e.body ?? {}) as Record<string, unknown>;
  const detail = typeof body.detail === "string" ? body.detail : "";
  const proxy = body.error as { code?: string; message?: string } | undefined;
  const code = proxy?.code ?? "";

  // Preferido: `code` estável do servidor → texto no idioma do usuário.
  const direct = typeof body.code === "string" ? body.code : "";
  if (direct && hasKey(`err.${direct}`)) {
    return t(`err.${direct}` as I18nKey, (body.params ?? {}) as Record<string, string | number>);
  }
  if (code && hasKey(`err.${code}`)) return t(`err.${code}` as I18nKey);
  // Abaixo: gateways antigos, sem `code` — casam por texto (legado; remover depois).
  // Só o CASAMENTO é por texto do servidor; o que se mostra é sempre `err.*`/`api.err.*`.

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
    // FastAPI: detail = [{loc: ["body", "campo"], msg}] — nomeia os campos.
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

/** Erros do POST /admin/providers/{id}/probe-models — o motivo do contrato
 * vem no corpo (provider_unreachable = rede; upstream_error com hint de
 * chave inválida no 401/403 upstream; 422 = provedor sem base_url). A
 * mensagem do servidor tem prioridade; os textos abaixo são o fallback
 * quando ela não chega. */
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
  if (code === "provider_unreachable" || e.status === 502) {
    return serverMsg || t("api.err.probeUnreachable");
  }
  if (e.status === 422) {
    return serverMsg || t("api.err.probeNoBaseUrl");
  }
  if (e.status === 404) return t("err.provider_not_found");
  return serverMsg || t("api.err.probeFailed");
}

/** Erros do PUT /admin/strategies/{id} — 400 recusa a configuração (modelo/
 * fallback inexistentes/desabilitados, ou a própria automatic, que só aceita
 * PUT /admin/router); 409 com "local provider" é a restrição da estratégia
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

// Erros do ENVIO de chat com model explícito (o proxy responde antes do
// stream começar — a requisição SSE falha com esses status). Retorna null
// quando o erro não é de seleção de modelo (o chamador mantém o comportamento
// de antes, ex.: banner de quota).
const SEND_MODEL_STATUS: Record<number, I18nKey> = {
  402: "api.send.quota",
  403: "api.send.forbidden",
  404: "api.send.gone",
  502: "api.send.unreachable",
};

/** Corpo do erro do proxy no caminho do send: o ApiError do SSE carrega o
 * resp.text() CRU (não-JSON vira texto) — parse tolerante para achar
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

/** 503 strategy_unconfigured: a estratégia escolhida não tem configuração
 * válida (ex.: Somente local sem modelo de provedor local). Mensagem clara
 * no banner do chat — o usuário sabe que é configuração de admin, não falha
 * transitória. Só entra quando o código é exatamente esse: um 503 de outra
 * causa mantém o comportamento genérico do chamador. */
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
