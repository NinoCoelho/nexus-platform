// Modos do chat: Auto (comportamento atual) e Plan (planejamento somente
// leitura; executar é ação do cartão, `execute` só existe por turno). Funções puras + persistência.

export type ChatMode = "auto" | "plan";

export const CHAT_MODES: readonly ChatMode[] = ["auto", "plan"];
export const CHAT_MODE_KEY = "nxp-chat-mode";
export const MODEL_BY_MODE_KEY = "nxp-chat-model-by-mode";

export type ModelByMode = Record<ChatMode, string>;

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

/** Lê o modelo por modo (dois slots); sem a chave, semeia com `legacyModel`.
 * Entradas ausentes/inválidas (inclusive `execute` antigo) são ignoradas. */
export function loadModelByMode(store: Store | null, legacyModel: string): ModelByMode {
  let saved: Partial<Record<string, unknown>> = {};
  try {
    const raw = store?.getItem(MODEL_BY_MODE_KEY);
    if (raw) saved = JSON.parse(raw) ?? {};
  } catch {
    /* JSON inválido/Storage bloqueado: usa o legado */
  }
  const pick = (m: ChatMode) =>
    typeof saved[m] === "string" && saved[m] ? (saved[m] as string) : legacyModel;
  return { auto: pick("auto"), plan: pick("plan") };
}

export function loadMode(): ChatMode {
  try {
    return parseMode(localStorage.getItem(CHAT_MODE_KEY));
  } catch {
    return "auto";
  }
}
