// i18n do painel — dicionário próprio, sem dependências (espelha web/src/i18n).
// Idioma: conta (GET /auth/me → language) › navegador › inglês.
// pt é a fonte; en e es são traduções; qualquer outro idioma cai em inglês.
// O painel não pode usar chrome.i18n (ele só segue o idioma do navegador), por
// isso o texto vive aqui. Nome/descrição do manifesto e os títulos do service
// worker ficam em _locales/ (e seguem o mesmo idioma resolvido).

import pt from "./i18n-pt.js";
import en from "./i18n-en.js";
import es from "./i18n-es.js";

export const LANGS = ["pt", "en", "es"];
export const SOURCE_LANG = "pt";
export const FALLBACK_LANG = "en";
export const LOCALES = { pt: "pt-BR", en: "en-US", es: "es" };
/** Chave em chrome.storage.local: espelho do idioma da conta ("" = automático). */
export const LANG_KEY = "nxLang";

export const DICTS = { pt, en, es };

/** "pt-BR" → "pt"; "es-MX" → "es"; desconhecido → null. */
export function matchLang(tag) {
  if (!tag) return null;
  const primary = String(tag).trim().toLowerCase().split(/[-_]/)[0];
  return LANGS.includes(primary) ? primary : null;
}

/** Primeiro idioma suportado da lista do navegador; senão inglês. */
export function detectBrowserLang(languages) {
  for (const tag of languages || []) {
    const m = matchLang(tag);
    if (m) return m;
  }
  return FALLBACK_LANG;
}

/** conta › espelho guardado (vale antes do login) › navegador › inglês.
 * Conta `null` = automático: segue o navegador. */
export function resolveLang({ account, stored, browser } = {}) {
  return matchLang(account) ?? matchLang(stored) ?? detectBrowserLang(browser);
}

export function browserLanguages() {
  const out = [];
  try {
    if (globalThis.chrome && chrome.i18n && chrome.i18n.getUILanguage) out.push(chrome.i18n.getUILanguage());
  } catch (_) {}
  try {
    const nav = globalThis.navigator;
    if (nav) out.push(...(nav.languages && nav.languages.length ? nav.languages : [nav.language]));
  } catch (_) {}
  return out.filter(Boolean);
}

// ── estado ───────────────────────────────────────────────────────────────
// Antes de initLang() (e nos testes) vale o idioma-fonte.
let current = SOURCE_LANG;
const listeners = new Set();

export const getLang = () => current;
export const onLangChange = (fn) => {
  listeners.add(fn);
  return () => listeners.delete(fn);
};

export function setLang(lang) {
  const next = matchLang(lang) || FALLBACK_LANG;
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.lang = LOCALES[next];
  }
  if (next === current) return false;
  current = next;
  for (const fn of listeners) fn(next);
  return true;
}

/** Lê o espelho guardado e resolve o idioma. Chamar antes da primeira renderização. */
export async function initLang(storage) {
  let stored = null;
  try {
    const d = await storage.get(LANG_KEY);
    stored = d && d[LANG_KEY];
  } catch (_) {}
  setLang(resolveLang({ stored, browser: browserLanguages() }));
  applyDom();
  return current;
}

/** Aplica o idioma vindo da conta (`/auth/me`). `null` = automático: apaga o
 * espelho e volta a seguir o navegador. Devolve true se o idioma mudou. */
export async function applyAccountLanguage(storage, lang) {
  const account = matchLang(lang);
  try {
    if (account) await storage.set({ [LANG_KEY]: account });
    else await storage.remove(LANG_KEY);
  } catch (_) {}
  const changed = setLang(resolveLang({ account, browser: browserLanguages() }));
  applyDom();
  return changed;
}

// ── tradução ─────────────────────────────────────────────────────────────
let pluralRules = null;
function pluralCategory(lang, n) {
  if (!pluralRules || pluralRules.lang !== lang) {
    pluralRules = { lang, rules: new Intl.PluralRules(LOCALES[lang]) };
  }
  return pluralRules.rules.select(n);
}

function lookup(key, lang, n) {
  const d = DICTS[lang];
  if (n !== undefined) {
    const hit = d[`${key}_${pluralCategory(lang, n)}`] ?? (n === 0 ? d[`${key}_zero`] : undefined);
    if (hit !== undefined) return hit;
    if (d[`${key}_other`] !== undefined) return d[`${key}_other`];
  }
  return d[key];
}

/** Texto traduzido; `vars.n` escolhe a forma plural (`chave_one` / `chave_other`).
 * Chave ausente devolve a própria chave. idioma → inglês → português. */
export function t(key, vars) {
  let s;
  for (const lang of [current, FALLBACK_LANG, SOURCE_LANG]) {
    s = lookup(key, lang, vars && vars.n);
    if (s !== undefined) break;
  }
  if (s === undefined) return key;
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name) => (name in vars ? String(vars[name]) : m));
}

/** Preenche os atributos data-i18n* de um subtree (padrão: o documento). */
export function applyDom(root) {
  const scope = root || (typeof document !== "undefined" ? document : null);
  if (!scope) return;
  const attrs = [
    ["data-i18n", (el, v) => { el.textContent = v; }],
    ["data-i18n-placeholder", (el, v) => el.setAttribute("placeholder", v)],
    ["data-i18n-title", (el, v) => el.setAttribute("title", v)],
    ["data-i18n-aria-label", (el, v) => el.setAttribute("aria-label", v)],
  ];
  for (const [attr, set] of attrs) {
    for (const el of scope.querySelectorAll(`[${attr}]`)) set(el, t(el.getAttribute(attr)));
  }
}
