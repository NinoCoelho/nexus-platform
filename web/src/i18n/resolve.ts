// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { FALLBACK_LANG, LANGS, type Lang } from "./config";

/** "pt-BR" → "pt"; "es-MX" → "es"; desconhecido → null. */
export function matchLang(tag: string | null | undefined): Lang | null {
  if (!tag) return null;
  const primary = tag.trim().toLowerCase().split(/[-_]/)[0];
  return (LANGS as readonly string[]).includes(primary) ? (primary as Lang) : null;
}

/** First supported language from the browser preference list; otherwise English. */
export function detectBrowserLang(languages: readonly string[]): Lang {
  for (const tag of languages) {
    const m = matchLang(tag);
    if (m) return m;
  }
  return FALLBACK_LANG;
}

export type ResolveInput = {
  enabled: boolean;
  /** Idioma gravado na conta (null/ausente = seguir o navegador). */
  account?: string | null;
  /** Last language chosen in this browser (account mirror; valid before login). */
  stored?: string | null;
  browser: readonly string[];
};

/** account › stored › browser › English. Disabled: always Portuguese. */
export function resolveLang(i: ResolveInput): Lang {
  if (!i.enabled) return "pt";
  return matchLang(i.account) ?? matchLang(i.stored) ?? detectBrowserLang(i.browser);
}
