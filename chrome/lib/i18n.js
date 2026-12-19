// Panel i18n — own dictionary, no dependencies (mirrors web/src/i18n).
// Language: account (GET /auth/me → language) › browser › English.
// pt is the source; en and es are translations; any other language falls back to English.
// The panel cannot use chrome.i18n (it only follows the browser language), so
// the text lives here. Manifest name/description and the service
// worker titles live in _locales/ (and follow the same resolved language).

import pt from "./i18n-pt.js";
import en from "./i18n-en.js";
import es from "./i18n-es.js";

export const LANGS = ["pt", "en", "es"];
export const SOURCE_LANG = "pt";
export const FALLBACK_LANG = "en";
export const LOCALES = { pt: "pt-BR", en: "en-US", es: "es" };
/** Key in chrome.storage.local: mirror of the account language ("" = automatic). */
export const LANG_KEY = "nxLang";

export const DICTS = { pt, en, es };

/** "pt-BR" → "pt"; "es-MX" → "es"; desconhecido → null. */
export function matchLang(tag) {
  if (!tag) return null;
  const primary = String(tag).trim().toLowerCase().split(/[-_]/)[0];
  return LANGS.includes(primary) ? primary : null;
}

/** First supported language from the browser list; otherwise English. */
export function detectBrowserLang(languages) {
  for (const tag of languages || []) {
    const m = matchLang(tag);
    if (m) return m;
  }
  return FALLBACK_LANG;
}

/** account › stored mirror (valid before login) › browser › English.
 * Account `null` = automatic: follows the browser. */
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

/** Reads the stored mirror and resolves the language. Call before the first render. */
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

/** Applies the language coming from the account (`/auth/me`). `null` = automatic: clears the
 * mirror and goes back to following the browser. Returns true if the language changed. */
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

// ── translation ─────────────────────────────────────────────────────────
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

/** Translated text; `vars.n` picks the plural form (`key_one` / `key_other`).
 * Missing key returns the key itself. language → English → Portuguese. */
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

/** Fills the data-i18n* attributes of a subtree (default: the document). */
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
