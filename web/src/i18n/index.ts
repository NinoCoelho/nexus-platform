// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

export { t, tList, hasKey, getLang, applyAccountLanguage, setLangPreference, i18nEnabled } from "./t";
export type { Vars } from "./t";
export { _setEnabledForTests } from "./t";
export { DICTS as __DICTS } from "./dict";
export { useT, useLang } from "./react";
export { errorMessage, frameErrorMessage } from "./errors";
export * from "./format";
export { LANGS, LANG_LABELS, LOCALES, type Lang } from "./config";
export type { AnyKey as I18nKey } from "./dict";
