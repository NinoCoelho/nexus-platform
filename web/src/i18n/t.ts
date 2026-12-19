// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { DICTS, type AnyKey, type Dict, type Entry } from "./dict";
import {
  FALLBACK_LANG, I18N_ENABLED, LOCALES, PREVIEW_KEY, SOURCE_LANG, STORAGE_KEY, type Lang,
} from "./config";
import { matchLang, resolveLang } from "./resolve";

export type Vars = Record<string, string | number> & { n?: number };

/* ---- estado (módulo; React assina via subscribe/getLang) -------------------- */

let forced: boolean | null = null;
/** Só para testes: liga/desliga o i18n sem depender de sessionStorage/URL. */
export function _setEnabledForTests(v: boolean | null): void {
  forced = v;
  recompute();
}

function enabled(): boolean {
  if (forced !== null) return forced;
  if (I18N_ENABLED) return true;
  try {
    const q = new URLSearchParams(window.location.search).get("i18n");
    if (q === "1") sessionStorage.setItem(PREVIEW_KEY, "1");
    return sessionStorage.getItem(PREVIEW_KEY) === "1";
  } catch {
    return false;
  }
}

function stored(): string | null {
  try { return localStorage.getItem(STORAGE_KEY); } catch { return null; }
}

function browserLangs(): readonly string[] {
  return typeof navigator === "undefined" ? [] : (navigator.languages?.length ? navigator.languages : [navigator.language]);
}

let account: string | null = null;
let current: Lang = resolveLang({ enabled: enabled(), stored: stored(), browser: browserLangs() });
const listeners = new Set<() => void>();
if (typeof document !== "undefined") document.documentElement.lang = LOCALES[current];

function recompute(): void {
  const next = resolveLang({ enabled: enabled(), account, stored: stored(), browser: browserLangs() });
  if (typeof document !== "undefined") document.documentElement.lang = LOCALES[next];
  if (next === current) return;
  current = next;
  listeners.forEach((l) => l());
}

export const getLang = (): Lang => current;
export function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** Aplica o idioma vindo da conta (`/auth/me`). `null` = automático: esquece o
 * espelho local e volta a seguir o navegador. */
export function applyAccountLanguage(lang: string | null | undefined): void {
  account = matchLang(lang);
  try {
    if (account) localStorage.setItem(STORAGE_KEY, account);
    else localStorage.removeItem(STORAGE_KEY);
  } catch { /* storage bloqueado */ }
  recompute();
}

/** Escolha local imediata (a gravação na conta é feita por quem chama). */
export function setLangPreference(lang: Lang | null): void {
  applyAccountLanguage(lang);
}

/** O seletor de idioma só aparece com o i18n ligado. */
export const i18nEnabled = enabled;

/* ---- tradução ------------------------------------------------------------- */

const PLURAL_RULES = new Map<Lang, Intl.PluralRules>();
function pluralCategory(lang: Lang, n: number): string {
  let r = PLURAL_RULES.get(lang);
  if (!r) { r = new Intl.PluralRules(LOCALES[lang]); PLURAL_RULES.set(lang, r); }
  return r.select(n);
}

function lookup(key: string, lang: Lang, n: number | undefined): Entry | undefined {
  const d: Dict = DICTS[lang];
  if (n !== undefined) {
    const exact = d[`${key}_${pluralCategory(lang, n)}`] ?? (n === 0 ? d[`${key}_zero`] : undefined);
    if (exact !== undefined) return exact;
    const other = d[`${key}_other`];
    if (other !== undefined) return other;
  }
  return d[key];
}

function entry(key: string, vars?: Vars): Entry | undefined {
  // idioma → inglês → português (fonte)
  for (const lang of [current, FALLBACK_LANG, SOURCE_LANG] as Lang[]) {
    const e = lookup(key, lang, vars?.n);
    if (e !== undefined) return e;
  }
  return undefined;
}

function fill(s: string, vars?: Vars): string {
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m));
}

/** Texto traduzido. Chave ausente devolve a própria chave (nunca tela em branco). */
export function t(key: AnyKey, vars?: Vars): string {
  const e = entry(key, vars);
  if (e === undefined) return key;
  return fill(Array.isArray(e) ? (e[0] ?? key) : e, vars);
}

/** Lista traduzida (ex.: palavras vivas). Chave ausente devolve []. */
export function tList(key: AnyKey, vars?: Vars): string[] {
  const e = entry(key, vars);
  if (e === undefined) return [];
  return (Array.isArray(e) ? e : [e]).map((s) => fill(s, vars));
}

/** A chave existe em algum idioma carregado? (mapeamento código→texto de erro) */
export function hasKey(key: string): boolean {
  return entry(key) !== undefined;
}
