// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useSyncExternalStore } from "react";
import { getLang, subscribe, t } from "./t";
import type { Lang } from "./config";

/** Assina o idioma: o componente re-renderiza quando ele muda. */
export function useLang(): Lang {
  return useSyncExternalStore(subscribe, getLang, getLang);
}

/** `const { t } = useT()` — como `t`, mas re-renderiza na troca de idioma. */
export function useT(): { t: typeof t; lang: Lang } {
  const lang = useLang();
  return { t, lang };
}
