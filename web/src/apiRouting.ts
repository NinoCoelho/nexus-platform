// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// NAIE fase 4 — contratos de roteamento no cliente: raciocínio do composer,
// metadados do `done`, retry-with e a observabilidade do admin. Tudo
// tolerante: campo ausente/rota 404 (gateway velho) = recurso escondido.

import { api, ApiError } from "./api";
import { fmtCurrency, t, type I18nKey } from "./i18n";
import { listModelCatalog, type UserModel } from "./apiModels";

/* ---- raciocínio no composer ------------------------------------------------ */

export type ReasoningChoice = "auto" | "off" | "low" | "medium" | "high" | "max";
const REASONING_IDS: ReasoningChoice[] = ["auto", "off", "low", "medium", "high", "max"];
const REASONING_LABEL_KEYS: Record<ReasoningChoice, I18nKey> = {
  auto: "api.reasoning.auto",
  off: "api.reasoning.off",
  low: "api.reasoning.low",
  medium: "api.reasoning.medium",
  high: "api.reasoning.high",
  max: "api.reasoning.max",
};
/** Opções do seletor de raciocínio, rotuladas no idioma corrente (chamar a cada render). */
export function reasoningChoices(): { id: ReasoningChoice; label: string }[] {
  return REASONING_IDS.map((id) => ({ id, label: t(REASONING_LABEL_KEYS[id]) }));
}
export const REASONING_KEY = "nxp-chat-reasoning";

export function loadReasoning(): ReasoningChoice {
  try {
    const v = localStorage.getItem(REASONING_KEY);
    return REASONING_IDS.some((id) => id === v) ? (v as ReasoningChoice) : "auto";
  } catch {
    return "auto";
  }
}

export function saveReasoning(v: ReasoningChoice) {
  try {
    localStorage.setItem(REASONING_KEY, v);
  } catch {
    /* Storage bloqueado — segue em memória */
  }
}

const REASONING_WORD_KEYS: Record<string, I18nKey | undefined> = {
  low: "api.reasoning.word.low",
  medium: "api.reasoning.word.medium",
  high: "api.reasoning.word.high",
  max: "api.reasoning.word.max",
};

/** "alto" para um nível efetivo; "" quando desligado/ausente (legenda quieta). */
export function reasoningWord(level: unknown): string {
  const key = typeof level === "string" ? REASONING_WORD_KEYS[level] : undefined;
  return key ? t(key) : "";
}

let catalogPromise: Promise<UserModel[]> | null = null;
/** Catálogo de modelos (uma busca por carga da página). Falha = []. */
export function loadModelCatalogOnce(): Promise<UserModel[]> {
  catalogPromise ??= listModelCatalog().then((c) => c.models).catch(() => {
    catalogPromise = null;
    return [] as UserModel[];
  });
  return catalogPromise;
}

/* ---- metadados de roteamento no `done` -------------------------------------- */

export type RoutingMeta = {
  calls?: number;
  model: string;
  upstream_model?: string;
  source?: string;
  attempts?: number;
  cost_estimate_usd?: number | null;
  reasoning_effective?: string | null;
  escalated?: boolean;
  tier?: string;
  domain?: string;
};

/** Normaliza `done.routing`; objeto inválido/sem modelo = undefined (sem legenda). */
export function parseRouting(raw: unknown): RoutingMeta | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const r = raw as Record<string, unknown>;
  if (typeof r.model !== "string" || !r.model) return undefined;
  const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
  return {
    calls: num(r.calls),
    model: r.model,
    upstream_model: typeof r.upstream_model === "string" ? r.upstream_model : undefined,
    source: typeof r.source === "string" ? r.source : undefined,
    attempts: num(r.attempts),
    cost_estimate_usd: num(r.cost_estimate_usd) ?? null,
    reasoning_effective: typeof r.reasoning_effective === "string" ? r.reasoning_effective : null,
    escalated: r.escalated === true,
    tier: typeof r.tier === "string" ? r.tier : undefined,
    domain: typeof r.domain === "string" ? r.domain : undefined,
  };
}

const SOURCE_LABEL_KEYS: Record<string, I18nKey | undefined> = {
  affinity: "api.source.affinity",
  classified: "api.source.classified",
  pinned: "api.source.pinned",
  explicit: "api.source.explicit",
};
export const sourceLabel = (s: string) => {
  const key = SOURCE_LABEL_KEYS[s];
  return key ? t(key) : s;
};

/** O que cada origem significa, para o tooltip da legenda. */
const SOURCE_HINT_KEYS: Record<string, I18nKey | undefined> = {
  affinity: "api.source.affinity.hint",
  classified: "api.source.classified.hint",
  pinned: "api.source.pinned.hint",
  explicit: "api.source.explicit.hint",
};
export const sourceHint = (s: string) => {
  const key = SOURCE_HINT_KEYS[s];
  return key ? t(key) : "";
};

/** "~US$ 0,003" — 3 casas (4 abaixo de um milésimo). */
export function formatUsd(v: number | null | undefined, approx = false): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const digits = v !== 0 && Math.abs(v) < 0.001 ? 4 : 3;
  return `${approx ? "~" : ""}${fmtCurrency(v, "USD", digits)}`;
}

/* ---- retry-with ------------------------------------------------------------- */

export type RetryOptions = {
  reasoning?: "auto" | "off" | "low" | "medium" | "high" | "max" | "higher";
  routing?: "economy" | "balanced" | "performance" | "local" | "automatic";
};

/** Mensagem amigável para o erro de um retry-with (409 com detail.reason, 404 = gateway velho). */
export function retryErrorMessage(e: unknown): string | null {
  if (!(e instanceof ApiError)) return null;
  if (e.status === 404 || e.status === 405) return t("api.retry.unavailable");
  if (e.status !== 409) return null;
  let body: unknown = e.body;
  if (typeof body === "string") {
    try { body = JSON.parse(body); } catch { /* texto cru */ }
  }
  const detail = (body as { detail?: unknown } | null)?.detail;
  const reason = typeof detail === "object" && detail !== null
    ? (detail as { reason?: unknown }).reason
    : undefined;
  switch (reason) {
    case "turn_active": return t("api.retry.turnActive");
    case "session_clearing": return t("api.retry.sessionClearing");
    case "parked_form": return t("api.retry.parkedForm");
    case "nothing_to_retry": return t("api.retry.nothing");
    default: return t("api.retry.default");
  }
}

/* ---- admin: observabilidade ------------------------------------------------- */

export type ClassifierDownload = { state: string; reason: string | null };
/** O que o painel pode gravar (PUT /admin/routing/classifier). */
export type ClassifierOverride = {
  implementation: "heuristic" | "spawn_router" | "onnx";
  auto_download?: boolean;
  model_path?: string;
  tokenizer_path?: string;
  input_names?: string[];
  timeout_ms?: number;
};

export type RoutingStatus = {
  shadow: boolean;
  max_total_attempts: number | null;
  retention_days: number | null;
  classifier_impl: string | null;
  classifier_download: ClassifierDownload | null;
  /** "panel" = override salvo pelo Admin; "toml" = [routing.classifier] */
  classifier_source: "panel" | "toml";
  classifier_override: ClassifierOverride | null;
  /** O heurístico está servindo no lugar do classificador escolhido (e por quê). */
  classifier_fallback: { active: boolean; reason: string | null };
};

export type RoutingCandidate = { model: string; score: number | null; discarded?: boolean | string; reason?: string };

export type RoutingDecision = {
  id: number | string;
  ts: string;
  user: string;
  session_id: string;
  requested: string;
  route_source: string;
  strategy: string;
  domain: string;
  tier: string;
  policy: string;
  reasoning_requested: string;
  reasoning_effective: string;
  model: string;
  upstream_model: string;
  provider_id: string;
  fallback_model: string;
  attempts: number | null;
  cost_estimate_usd: number | null;
  cost_actual_usd: number | null;
  latency_ms: number | null;
  status: string;
  http_status: number | null;
  shadow_model: string;
  shadow_policy: string;
  /** NAIE 5: quem classificou (heuristic / spawn-router-…), o tier dele e a opinião da outra ponta (heurística ou sombra). */
  classifier: string;
  classifier_tier: string;
  classifier_shadow_tier: string;
  candidates: RoutingCandidate[];
};

export type RoutingSummary = {
  total: number;
  by_model: { model: string; count: number; est_usd: number | null; actual_usd: number | null }[];
  by_source: Record<string, number>;
  by_policy: Record<string, number>;
  /** por que a afinidade reaproveitou o modelo: tool_loop | same_or_lower_tier */
  by_affinity_reason: Record<string, number>;
  fallback_rate: number | null;
  avg_attempts: number | null;
  error_rate: number | null;
  shadow: { compared: number; agree: number; disagree: number } | null;
  /** tier do classificador servido × opinião da heurística, no mesmo turno */
  classifier_shadow: { compared: number; agree: number; disagree: number } | null;
};

export type DecisionFilters = { model?: string; source?: string; status?: string };

const str = (v: unknown) => (typeof v === "string" ? v : v == null ? "" : String(v));
const numOrNull = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

export async function getRoutingStatus(): Promise<RoutingStatus> {
  const d = await api<Record<string, unknown>>("GET", "/admin/routing/status");
  return {
    shadow: d.shadow === true,
    max_total_attempts: numOrNull(d.max_total_attempts),
    retention_days: numOrNull(d.retention_days),
    ...classifierInfo(d.classifier),
  };
}

function classifierInfo(
  c: unknown,
): Pick<
  RoutingStatus,
  "classifier_impl" | "classifier_download" | "classifier_source" | "classifier_override" | "classifier_fallback"
> {
  const o = (c && typeof c === "object" ? c : {}) as Record<string, unknown>;
  const dl = o.download && typeof o.download === "object" ? (o.download as Record<string, unknown>) : null;
  const ov = o.override && typeof o.override === "object" ? (o.override as ClassifierOverride) : null;
  return {
    classifier_source: o.source === "panel" ? "panel" : "toml",
    classifier_override: ov,
    classifier_fallback: {
      active: o.fallback_active === true,
      reason: typeof o.fallback_reason === "string" ? o.fallback_reason : null,
    },
    classifier_impl: typeof o.implementation === "string" ? o.implementation : null,
    classifier_download: dl
      ? { state: String(dl.state ?? ""), reason: typeof dl.reason === "string" ? dl.reason : null }
      : null,
  };
}

function countMap(v: unknown): Record<string, number> {
  const out: Record<string, number> = {};
  if (v && typeof v === "object") {
    for (const [k, n] of Object.entries(v as Record<string, unknown>)) if (typeof n === "number") out[k] = n;
  }
  return out;
}

/** Escolhe o classificador (vale em todos os processos em segundos, sem restart). */
export async function setRoutingClassifier(body: ClassifierOverride): Promise<void> {
  await api("PUT", "/admin/routing/classifier", body);
}

/** Remove o override do painel: volta ao [routing.classifier] do TOML. */
export async function resetRoutingClassifier(): Promise<void> {
  await api("DELETE", "/admin/routing/classifier");
}

export async function getRoutingSummary(days = 7): Promise<RoutingSummary> {
  const d = await api<Record<string, unknown>>("GET", `/admin/routing/summary?days=${days}`);
  const sh = d.shadow as Record<string, unknown> | null | undefined;
  const csh = d.classifier_shadow as Record<string, unknown> | null | undefined;
  return {
    total: numOrNull(d.total) ?? 0,
    by_model: (Array.isArray(d.by_model) ? d.by_model : []).map((m: Record<string, unknown>) => ({
      model: str(m.model), count: numOrNull(m.count) ?? 0,
      est_usd: numOrNull(m.est_usd), actual_usd: numOrNull(m.actual_usd),
    })),
    by_source: countMap(d.by_source),
    by_policy: countMap(d.by_policy),
    by_affinity_reason: countMap(d.by_affinity_reason),
    fallback_rate: numOrNull(d.fallback_rate),
    avg_attempts: numOrNull(d.avg_attempts),
    error_rate: numOrNull(d.error_rate),
    shadow: sh && typeof sh === "object"
      ? { compared: numOrNull(sh.compared) ?? 0, agree: numOrNull(sh.agree) ?? 0, disagree: numOrNull(sh.disagree) ?? 0 }
      : null,
    classifier_shadow: csh && typeof csh === "object"
      ? { compared: numOrNull(csh.compared) ?? 0, agree: numOrNull(csh.agree) ?? 0, disagree: numOrNull(csh.disagree) ?? 0 }
      : null,
  };
}

function toDecision(r: Record<string, unknown>): RoutingDecision {
  return {
    id: typeof r.id === "number" || typeof r.id === "string" ? r.id : "",
    ts: str(r.ts),
    user: str(r.user_email ?? r.user_id),
    session_id: str(r.session_id),
    requested: str(r.requested),
    route_source: str(r.route_source),
    strategy: str(r.strategy),
    domain: str(r.domain),
    tier: str(r.tier),
    policy: str(r.policy),
    reasoning_requested: str(r.reasoning_requested),
    reasoning_effective: str(r.reasoning_effective),
    model: str(r.model),
    upstream_model: str(r.upstream_model),
    provider_id: str(r.provider_id),
    fallback_model: str(r.fallback_model),
    attempts: numOrNull(r.attempts),
    cost_estimate_usd: numOrNull(r.cost_estimate_usd),
    cost_actual_usd: numOrNull(r.cost_actual_usd),
    latency_ms: numOrNull(r.latency_ms),
    status: str(r.status),
    http_status: numOrNull(r.http_status),
    shadow_model: str(r.shadow_model),
    shadow_policy: str(r.shadow_policy),
    classifier: str(r.classifier),
    classifier_tier: str(r.classifier_tier),
    classifier_shadow_tier: str(r.classifier_shadow_tier),
    candidates: (Array.isArray(r.candidates) ? r.candidates : []).map((c: Record<string, unknown>) => ({
      model: str(c.model),
      score: numOrNull(c.score),
      discarded: typeof c.discarded === "boolean" || typeof c.discarded === "string" ? c.discarded : undefined,
      reason: typeof c.reason === "string" ? c.reason : undefined,
    })),
  };
}

export async function listRoutingDecisions(
  f: DecisionFilters & { limit?: number; before_id?: number | string | null },
): Promise<{ items: RoutingDecision[]; next_before_id: number | string | null }> {
  const q = new URLSearchParams();
  q.set("limit", String(f.limit ?? 50));
  if (f.before_id != null && f.before_id !== "") q.set("before_id", String(f.before_id));
  for (const k of ["model", "source", "status"] as const) if (f[k]) q.set(k, f[k]!);
  const d = await api<{ items?: unknown; next_before_id?: unknown }>("GET", `/admin/routing/decisions?${q}`);
  const nb = d.next_before_id;
  return {
    items: (Array.isArray(d.items) ? d.items : []).map((r) => toDecision(r as Record<string, unknown>)),
    next_before_id: typeof nb === "number" || typeof nb === "string" ? nb : null,
  };
}
