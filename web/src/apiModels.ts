// Cliente dos endpoints de modelos e router (/admin/models, /admin/router,
// /api/models) — consumido pelas telas de admin e pelo seletor do composer.
//
// Shapes vêm de routes_models.py: a linha do admin é a row da tabela
// `models` (bools chegam como 0/1 do SQLite — normalizados aqui); o router é
// {default_model, fallback_model, complex_enabled, complex_model}; o seletor
// do usuário devolve só {name, default} dos modelos habilitados visíveis ao
// grupo — sem base_url, sem nome de env var (o valor nunca existe no server).

import { api, ApiError } from "./api";

export type ModelRow = {
  name: string;
  base_url: string;
  api_key_env: string; // NOME da env var — o valor da chave nunca trafega
  upstream_model: string;
  input_price: number; // US$ / Mtok
  output_price: number; // US$ / Mtok
  is_default: boolean;
  enabled: boolean;
  updated_at: string | null;
};

export type ModelPayload = {
  name: string;
  base_url: string;
  api_key_env: string;
  upstream_model: string;
  input_price: number;
  output_price: number;
  is_default: boolean;
  enabled: boolean;
};

/** PATCH parcial — campo ausente permanece como está (o nome não muda). */
export type ModelPatch = {
  base_url?: string;
  api_key_env?: string;
  upstream_model?: string;
  input_price?: number;
  output_price?: number;
  is_default?: boolean;
  enabled?: boolean;
};

export type RouterConfig = {
  default_model: string | null;
  fallback_model: string | null;
  complex_enabled: boolean;
  complex_model: string | null;
};

export type UserModel = { name: string; default: boolean };

/* ---- normalização (0/1 do SQLite → boolean de verdade) ------------------- */

function asBool(v: unknown): boolean {
  return v === true || v === 1 || v === "1";
}

function normalizeModel(row: Record<string, unknown>): ModelRow {
  return {
    name: String(row.name ?? ""),
    base_url: String(row.base_url ?? ""),
    api_key_env: String(row.api_key_env ?? ""),
    upstream_model: String(row.upstream_model ?? ""),
    input_price: Number(row.input_price ?? 0),
    output_price: Number(row.output_price ?? 0),
    is_default: asBool(row.is_default),
    enabled: asBool(row.enabled),
    updated_at: typeof row.updated_at === "string" ? row.updated_at : null,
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

export async function listUserModels(): Promise<UserModel[]> {
  const data = await api<{ models?: { name: string; default: boolean }[] }>("GET", "/api/models");
  return (data.models ?? []).map((m) => ({ name: String(m.name), default: Boolean(m.default) }));
}

/* ---- erros ---------------------------------------------------------------- */
//
// Duas famílias chegam como ApiError: HTTPException do FastAPI (body
// {detail: "…"}) e o JSON do proxy ({error: {code, message}}). Traduzimos
// os motivos conhecidos — em especial os 409 de default ativo, cujo texto
// do servidor é o que a UI deve mostrar.

export function describeModelError(e: unknown): string {
  if (!(e instanceof ApiError)) return String(e);
  const body = (e.body ?? {}) as Record<string, unknown>;
  const detail = typeof body.detail === "string" ? body.detail : "";
  const proxy = body.error as { code?: string; message?: string } | undefined;
  const code = proxy?.code ?? "";

  if (detail.includes("default") && detail.includes("promote another model")) {
    return "Este modelo é o default ativo — promova outro modelo antes de removê-lo ou desabilitá-lo.";
  }
  if (detail.includes("already exists")) return "Já existe um modelo com esse nome.";
  if (detail.includes("reserved")) return "\"auto\" é um nome reservado do roteador — escolha outro.";
  if (detail.includes("model is disabled")) {
    return "O modelo está desabilitado — habilite-o (ou escolha outro) antes de usar no router.";
  }
  if (detail.includes("no such model")) return "Modelo não encontrado — a lista pode estar desatualizada.";
  if (code === "model_not_allowed") return "Este grupo não tem acesso ao modelo selecionado.";
  if (code === "unknown_model") return "O modelo não existe mais — atualize a lista e escolha outro.";
  if (code === "quota_exceeded") return "Quota excedida — aguarde a próxima semana ou use um reset.";
  if (code === "upstream_error") return "Provedor do modelo inalcançável — tente de novo ou troque de modelo.";
  if (e.status === 422) {
    return "Dados inválidos — confira a base URL (http/https), o NOME da env var (MAIÚSCULAS_E_) e preços ≥ 0.";
  }
  if (e.status === 404) return "Modelo não encontrado.";
  return detail || proxy?.message || String(e);
}

// Erros do ENVIO de chat com model explícito (o proxy responde antes do
// stream começar — a requisição SSE falha com esses status). Retorna null
// quando o erro não é de seleção de modelo (o chamador mantém o comportamento
// de antes, ex.: banner de quota).
const SEND_MODEL_STATUS: Record<number, string> = {
  402: "Quota excedida para este modelo — aguarde o próximo período ou escolha outro no seletor.",
  403: "Este grupo não tem acesso ao modelo selecionado — escolha outro no seletor.",
  404: "O modelo selecionado não existe mais (removido ou renomeado) — escolha outro no seletor.",
  502: "O provedor do modelo está inalcançável — tente novamente ou escolha outro modelo.",
};

export function describeSendModelError(e: unknown): string | null {
  if (e instanceof ApiError) {
    const msg = SEND_MODEL_STATUS[e.status];
    if (msg) return msg;
  }
  return null;
}
