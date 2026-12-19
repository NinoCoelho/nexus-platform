// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Modos do chat: Auto (comportamento atual) e Plan (planejamento somente
// leitura; executar é ação do cartão, `execute` só existe por turno). Funções puras + persistência.

export type ChatMode = "auto" | "plan";

export const CHAT_MODES: readonly ChatMode[] = ["auto", "plan"];
export const CHAT_MODE_KEY = "nxp-chat-mode";
export const MODEL_BY_MODE_KEY = "nxp-chat-model-by-mode";

/** Slots de modelo: um por modo + `execute` (modelo do turno de execução do plano; não é um modo). */
export type ModelSlot = ChatMode | "execute";
export type ModelByMode = Record<ModelSlot, string>;

/** Liga/desliga o Plan. */
export function nextMode(m: ChatMode): ChatMode {
  return m === "auto" ? "plan" : "auto";
}

/** `execute` (legado) vira `auto`: execução agora é só flag por turno. */
export function parseMode(v: unknown): ChatMode {
  return v === "plan" ? "plan" : "auto";
}

/** Modo enviado no turno: `execute` no meio de uma execução (plano
 * approved/executing com turno em andamento); senão o valor do toggle. */
export function sendMode(toggle: ChatMode, planStatus: string | null | undefined, busy: boolean): string {
  return busy && (planStatus === "approved" || planStatus === "executing") ? "execute" : toggle;
}

type Store = Pick<Storage, "getItem">;

/** Lê o modelo por slot (auto, plan, execute); sem a chave, semeia com `legacyModel`.
 * Entradas ausentes/inválidas são ignoradas. */
export function loadModelByMode(store: Store | null, legacyModel: string): ModelByMode {
  let saved: Partial<Record<string, unknown>> = {};
  try {
    const raw = store?.getItem(MODEL_BY_MODE_KEY);
    if (raw) saved = JSON.parse(raw) ?? {};
  } catch {
    /* JSON inválido/Storage bloqueado: usa o legado */
  }
  const pick = (m: ModelSlot) =>
    typeof saved[m] === "string" && saved[m] ? (saved[m] as string) : legacyModel;
  return { auto: pick("auto"), plan: pick("plan"), execute: pick("execute") };
}

export function loadMode(): ChatMode {
  try {
    return parseMode(localStorage.getItem(CHAT_MODE_KEY));
  } catch {
    return "auto";
  }
}

/** Padrões do gateway por papel (flags "padrão do plano" / "padrão da execução" na lista de modelos). */
export type RoleDefaults = { plan?: string; execute?: string };

function readSaved(store: Pick<Storage, "getItem"> | null): Partial<Record<ModelSlot, unknown>> {
  try {
    const raw = store?.getItem(MODEL_BY_MODE_KEY);
    return raw ? (JSON.parse(raw) ?? {}) : {};
  } catch {
    return {};
  }
}

/** Modo plano/execução SEM escolha salva herda o padrão do gateway; quem já escolheu não muda.
 * Só em memória: nada é gravado, então trocar o padrão no admin vale na próxima abertura. */
export function applyRoleDefaults(
  store: Pick<Storage, "getItem"> | null,
  current: ModelByMode,
  defaults: RoleDefaults,
): ModelByMode {
  const saved = readSaved(store);
  const out = { ...current };
  for (const m of ["plan", "execute"] as const) {
    if (!saved[m] && defaults[m]) out[m] = defaults[m] as string;
  }
  return out;
}

/** Grava SÓ a escolha deste modo (mescla com o salvo): padrões herdados dos outros modos não congelam. */
export function saveModelChoice(
  store: Pick<Storage, "getItem" | "setItem"> | null,
  mode: ModelSlot,
  model: string,
): void {
  try {
    store?.setItem(MODEL_BY_MODE_KEY, JSON.stringify({ ...readSaved(store), [mode]: model }));
  } catch {
    /* Storage cheio/bloqueado — segue só em memória */
  }
}
