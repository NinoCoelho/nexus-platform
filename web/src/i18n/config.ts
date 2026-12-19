// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** i18n configuration. Own dictionary (no library): pt is the source,
 * en and es are translations; any other language falls back to English. */

export const LANGS = ["pt", "en", "es"] as const;
export type Lang = (typeof LANGS)[number];

/** Turns on browser detection and the selector. When off, everything renders in
 * Portuguese; `?i18n=1` in the URL turns it on just to preview (stays in the tab). */
export const I18N_ENABLED = true;

export const SOURCE_LANG: Lang = "pt";
/** Fallback language: what the browser requests and we do not support, and a missing key. */
export const FALLBACK_LANG: Lang = "en";

/** Locale do `Intl` por idioma. */
export const LOCALES: Record<Lang, string> = { pt: "pt-BR", en: "en-US", es: "es" };
export const LANG_LABELS: Record<Lang, string> = { pt: "Português", en: "English", es: "Español" };

export const STORAGE_KEY = "nxp-lang";
export const PREVIEW_KEY = "nxp-i18n-preview";
