// Política de ações do page tool no navegador do usuário.
//
// Regra: toda ação que altera a página exige confirmação do usuário no painel.
// A política vale AQUI (cliente) — o rótulo `mutable` do servidor só soma:
// nunca reduz. O usuário pode, por escolha explícita, lembrar "sempre neste
// site" para uma ação (revogável); isso conta como confirmação dele.

import { t } from "./i18n.js";

export const MUTABLE = new Set(["click", "type", "navigate"]);
export const READ_ONLY = new Set([
  "read", "transcript", "find_element", "inspect_element", "viewport_info",
  "page_signature", "interactive_map", "screenshot", "scroll",
]);
// Fora do escopo da extensão: JS arbitrário (sem eval), login com senha
// guardada e ações que dependem de estado do núcleo local.
export const UNSUPPORTED = new Set(["js", "fill_login", "extract", "save_flow", "replay", "flows"]);

const UNSUPPORTED_MSG = {
  js: "a extensão não executa JavaScript arbitrário na página; use read/click/type",
  fill_login: "a extensão nunca preenche senhas; peça ao usuário para entrar na conta",
};

export function unsupportedReason(action) {
  if (!UNSUPPORTED.has(action)) return null;
  return UNSUPPORTED_MSG[action] || `a ação '${action}' não está disponível na extensão`;
}

/** Ação desconhecida é tratada como mutável (falha segura). */
export function isMutable(action, serverFlag = false) {
  if (serverFlag === true) return true;
  return !READ_ONLY.has(action);
}

/**
 * Decide o que fazer: "deny" (não suportada), "run" (somente leitura ou
 * origem já confiável para a ação) ou "confirm" (perguntar ao usuário).
 * `trusted` = { [origin]: [actions] }.
 */
export function decide({ action, serverMutable = false, origin = "", trusted = {} }) {
  if (UNSUPPORTED.has(action)) return "deny";
  if (!isMutable(action, serverMutable)) return "run";
  if (origin && (trusted[origin] || []).includes(action)) return "run";
  return "confirm";
}

/** Campos que o agente jamais deve preencher/ler (senhas, cartões, OTP). */
export function isSensitiveField({ type = "", autocomplete = "", name = "" } = {}) {
  const t = String(type).toLowerCase();
  const ac = String(autocomplete).toLowerCase();
  if (t === "password") return true;
  if (/(^|\s)(cc-|current-password|new-password|one-time-code)/.test(ac)) return true;
  return /pass(word|wd)?$|senha|cvv|cvc/i.test(String(name));
}

/** Resumo legível da ação, para o cartão de confirmação (sem valores digitados). */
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
