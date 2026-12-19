// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Chat modes (Auto / Plan), per-mode model slots and reasoning — pure helpers.
// Port of web/src/components/chat/modes.ts + chatBody.ts + the role-default
// logic of ModelPicker; the panel persists the results in chrome.storage.local.

export const STRATEGIES = ["automatic", "economy", "balanced", "performance", "local"];
export const REASONING_LEVELS = ["auto", "off", "low", "medium", "high", "max"];

export function parseMode(v) {
  return v === "plan" ? "plan" : "auto";
}

export function nextMode(m) {
  return m === "auto" ? "plan" : "auto";
}

/** `execute` only exists per turn: plan approved/executing while a turn runs. */
export function sendMode(toggle, planStatus, busy) {
  return busy && (planStatus === "approved" || planStatus === "executing") ? "execute" : toggle;
}

export function parseReasoning(v) {
  return REASONING_LEVELS.includes(v) ? v : "auto";
}

/** Saved choices per slot ("" = Auto). Anything malformed is ignored. */
export function parseModelBy(raw, legacyModel = "") {
  const o = raw && typeof raw === "object" ? raw : {};
  const pick = (k) => (typeof o[k] === "string" ? o[k] : null);
  return { auto: pick("auto") ?? legacyModel, plan: pick("plan"), execute: pick("execute") };
}

/** Model to send for a turn. plan → plan slot (falls back to the role default,
 * then to the auto choice); execute → execute slot, same fallbacks. */
export function modelForTurn(mode, saved, defaults = {}, autoModel = "") {
  if (mode === "plan") return (saved.plan ?? defaults.plan ?? autoModel) || "";
  if (mode === "execute") return (saved.execute ?? defaults.execute ?? autoModel) || "";
  return autoModel || "";
}

/** Value the model chip shows for a slot (same fallbacks as modelForTurn). */
export function slotValue(slot, saved, defaults = {}) {
  const auto = saved.auto || "";
  if (slot === "auto") return auto;
  return (saved[slot] ?? defaults[slot] ?? auto) || "";
}

/** Role defaults flagged by the gateway in GET /api/models. */
export function roleDefaults(models) {
  const find = (k) => (models || []).find((m) => m && m[k]);
  const p = find("default_plan");
  const e = find("default_execute");
  return { plan: p ? p.name : undefined, execute: e ? e.name : undefined };
}

/** Whether the model is known NOT to support reasoning (hide the picker). */
export function reasoningUnsupported(model, catalogModels) {
  if (!model || model === "auto" || model.startsWith("strategy:")) return false;
  const m = (catalogModels || []).find((x) => x.name === model);
  return !!m && Array.isArray(m.reasoning_levels) && m.reasoning_levels.length === 0;
}

/** Body of POST /chat/stream — shared by new turns and queued messages so the
 * `mode` never goes missing on a path (message sent mid-turn). */
export function buildChatBody({ text, sessionId, projectId, model, mode, reasoning, attachments }) {
  const body = { message: text, surface: "chrome-extension" };
  if (sessionId) body.session_id = sessionId;
  if (projectId) body.project_id = projectId;
  if (model) body.model = model;
  body.mode = mode || "auto";
  if (reasoning && reasoning !== "auto") body.inference = { reasoning };
  if (attachments && attachments.length) body.attachments = attachments;
  return body;
}

/** Context ring zone from a snapshot {pct, zone}. */
export function ctxZone(snap) {
  const z = String((snap && snap.zone) || "").toLowerCase();
  if (["red", "critical", "hot"].includes(z)) return "hot";
  if (["yellow", "orange", "warn", "warning"].includes(z)) return "warn";
  if (["green", "ok"].includes(z)) return "ok";
  const pct = (snap && snap.pct) || 0;
  return pct >= 85 ? "hot" : pct >= 60 ? "warn" : "ok";
}

/** SSE `context` event → snapshot, or null. Port of the web's toSnapshot:
 * `pct` may be a fraction (0–1) and the window may be 0 (old worker). */
export function ctxSnapshot(d) {
  const used = Number(d.estimated_context_tokens ?? 0);
  let win = Number(d.context_window_tokens ?? 0);
  const rawPct = d.pct ?? d.context_pct;
  let frac = rawPct === undefined || rawPct === null ? NaN : Number(rawPct);
  if (frac > 1) frac = frac / 100;
  if (win <= 0 && frac > 0 && used > 0) win = Math.round(used / frac);
  if (!(win > 0)) return null;
  const pct = used > 0 ? (used / win) * 100 : Number.isFinite(frac) ? frac * 100 : 0;
  return { used, window: win, pct: Math.max(0, Math.min(100, pct)), zone: d.zone ?? d.context_zone };
}
