// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Chat modes: Auto (current behavior) and Plan (read-only planning;
// executing is a card action, `execute` only exists per turn). Pure functions + persistence.

export type ChatMode = "auto" | "plan";

export const CHAT_MODES: readonly ChatMode[] = ["auto", "plan"];
export const CHAT_MODE_KEY = "nxp-chat-mode";
export const MODEL_BY_MODE_KEY = "nxp-chat-model-by-mode";

/** Model slots: one per mode + `execute` (model of the plan execution turn; not a mode). */
export type ModelSlot = ChatMode | "execute";
export type ModelByMode = Record<ModelSlot, string>;

/** Liga/desliga o Plan. */
export function nextMode(m: ChatMode): ChatMode {
  return m === "auto" ? "plan" : "auto";
}

/** `execute` (legacy) becomes `auto`: execution is now just a per-turn flag. */
export function parseMode(v: unknown): ChatMode {
  return v === "plan" ? "plan" : "auto";
}

/** Mode sent on the turn: `execute` in the middle of an execution (plan
 * approved/executing with a turn in progress); otherwise the toggle value. */
export function sendMode(toggle: ChatMode, planStatus: string | null | undefined, busy: boolean): string {
  return busy && (planStatus === "approved" || planStatus === "executing") ? "execute" : toggle;
}

type Store = Pick<Storage, "getItem">;

/** Reads the model per slot (auto, plan, execute); without the key, seeds with `legacyModel`.
 * Missing/invalid entries are ignored. */
export function loadModelByMode(store: Store | null, legacyModel: string): ModelByMode {
  let saved: Partial<Record<string, unknown>> = {};
  try {
    const raw = store?.getItem(MODEL_BY_MODE_KEY);
    if (raw) saved = JSON.parse(raw) ?? {};
  } catch {
    /* invalid JSON/blocked Storage: use the legacy value */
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

/** Gateway defaults per role ("plan default" / "execution default" flags in the model list). */
export type RoleDefaults = { plan?: string; execute?: string };

function readSaved(store: Pick<Storage, "getItem"> | null): Partial<Record<ModelSlot, unknown>> {
  try {
    const raw = store?.getItem(MODEL_BY_MODE_KEY);
    return raw ? (JSON.parse(raw) ?? {}) : {};
  } catch {
    return {};
  }
}

/** Plan/execution mode WITHOUT a saved choice inherits the gateway default; those who already chose don't change.
 * In memory only: nothing is written, so changing the default in admin applies on next open. */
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

/** Writes ONLY this mode's choice (merged with the saved one): inherited defaults of other modes don't freeze. */
export function saveModelChoice(
  store: Pick<Storage, "getItem" | "setItem"> | null,
  mode: ModelSlot,
  model: string,
): void {
  try {
    store?.setItem(MODEL_BY_MODE_KEY, JSON.stringify({ ...readSaved(store), [mode]: model }));
  } catch {
    /* Storage full/blocked — continue in memory only */
  }
}
