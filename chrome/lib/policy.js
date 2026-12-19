// Policy for page tool actions in the user's browser.
//
// Rule: every action that changes the page requires user confirmation in the panel.
// The policy holds HERE (client) — the server `mutable` label only adds:
// it never reduces. The user may, by explicit choice, remember "always on this
// site" for an action (revocable); that counts as their confirmation.

import { t } from "./i18n.js";

export const MUTABLE = new Set(["click", "type", "navigate"]);
export const READ_ONLY = new Set([
  "read", "transcript", "find_element", "inspect_element", "viewport_info",
  "page_signature", "interactive_map", "screenshot", "scroll",
]);
// Outside the extension scope: arbitrary JS (no eval), login with a saved
// password and actions that depend on local core state.
export const UNSUPPORTED = new Set(["js", "fill_login", "extract", "save_flow", "replay", "flows"]);

const UNSUPPORTED_MSG = {
  js: "the extension does not run arbitrary JavaScript on the page; use read/click/type",
  fill_login: "the extension never fills in passwords; ask the user to sign in to the account",
};

export function unsupportedReason(action) {
  if (!UNSUPPORTED.has(action)) return null;
  return UNSUPPORTED_MSG[action] || `action '${action}' is not available in the extension`;
}

/** Unknown action is treated as mutable (fail safe). */
export function isMutable(action, serverFlag = false) {
  if (serverFlag === true) return true;
  return !READ_ONLY.has(action);
}

/**
 * Decides what to do: "deny" (unsupported), "run" (read-only or
 * origin already trusted for the action) or "confirm" (ask the user).
 * `trusted` = { [origin]: [actions] }.
 */
export function decide({ action, serverMutable = false, origin = "", trusted = {} }) {
  if (UNSUPPORTED.has(action)) return "deny";
  if (!isMutable(action, serverMutable)) return "run";
  if (origin && (trusted[origin] || []).includes(action)) return "run";
  return "confirm";
}

/** Fields the agent must never fill/read (passwords, cards, OTP). */
export function isSensitiveField({ type = "", autocomplete = "", name = "" } = {}) {
  const t = String(type).toLowerCase();
  const ac = String(autocomplete).toLowerCase();
  if (t === "password") return true;
  if (/(^|\s)(cc-|current-password|new-password|one-time-code)/.test(ac)) return true;
  return /pass(word|wd)?$|senha|cvv|cvc/i.test(String(name));
}

/** Human-readable action summary, for the confirmation card (without typed values). */
export function describeAction(action, params = {}) {
  const alvo = params.selector || params.text || t("policy.element");
  switch (action) {
    case "click":
      return t("policy.click", { target: String(alvo).slice(0, 80) });
    case "type":
      return t(params.submit ? "policy.typeSubmit" : "policy.type", { target: String(params.selector || "").slice(0, 80) });
    case "navigate":
      return t("policy.navigate", { url: String(params.url || "").slice(0, 120) });
    default:
      return t("policy.default", { action });
  }
}
