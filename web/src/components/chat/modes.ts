// Modos do chat: Auto (comportamento atual), Plan (planejamento somente
// leitura) e Execute (roda um plano aprovado). Funções puras + persistência.

export type ChatMode = "auto" | "plan" | "execute";

export const CHAT_MODES: readonly ChatMode[] = ["auto", "plan", "execute"];
export const CHAT_MODE_KEY = "nxp-chat-mode";
export const MODEL_BY_MODE_KEY = "nxp-chat-model-by-mode";

export type ModelByMode = Record<ChatMode, string>;

/** auto → plan → execute → auto. */
export function nextMode(m: ChatMode): ChatMode {
  return CHAT_MODES[(CHAT_MODES.indexOf(m) + 1) % CHAT_MODES.length];
}

export function parseMode(v: unknown): ChatMode {
  return CHAT_MODES.includes(v as ChatMode) ? (v as ChatMode) : "auto";
}

type Store = Pick<Storage, "getItem">;

/** Lê o modelo por modo; sem a chave nova, semeia os três com `legacyModel`
 * (o valor antigo de `nxp-chat-model`). Modos ausentes/ inválidos caem no legado. */
export function loadModelByMode(store: Store | null, legacyModel: string): ModelByMode {
  let saved: Partial<Record<ChatMode, unknown>> = {};
  try {
    const raw = store?.getItem(MODEL_BY_MODE_KEY);
    if (raw) saved = JSON.parse(raw) ?? {};
  } catch {
    /* JSON inválido/Storage bloqueado: usa o legado */
  }
  const pick = (m: ChatMode) =>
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
