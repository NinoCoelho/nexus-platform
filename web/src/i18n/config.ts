/** Configuração do i18n. Dicionário próprio (sem biblioteca): pt é a fonte,
 * en e es são traduções; qualquer outro idioma cai em inglês. */

export const LANGS = ["pt", "en", "es"] as const;
export type Lang = (typeof LANGS)[number];

/** Liga a detecção por navegador e o seletor. Desligado até a última onda de
 * tradução (nada de interface meio traduzida); `?i18n=1` na URL liga só para
 * pré-visualizar (fica na aba). */
export const I18N_ENABLED = false;

export const SOURCE_LANG: Lang = "pt";
/** Idioma de reserva: o que o navegador pede e não suportamos, e chave ausente. */
export const FALLBACK_LANG: Lang = "en";

/** Locale do `Intl` por idioma. */
export const LOCALES: Record<Lang, string> = { pt: "pt-BR", en: "en-US", es: "es" };
export const LANG_LABELS: Record<Lang, string> = { pt: "Português", en: "English", es: "Español" };

export const STORAGE_KEY = "nxp-lang";
export const PREVIEW_KEY = "nxp-i18n-preview";
