// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Cor por calendário. Vive no engine (campo `color` do calendário); guardamos o
 * nome do token de tema (nunca um hex), assim a cor acompanha claro/escuro.
 * O localStorage é só legado: valores antigos migram para o engine uma vez
 * (ver `migrateLegacyColors`) e ficam como fallback até isso acontecer.
 */
import { t } from "../../i18n";

export const CAL_COLORS: { token: string }[] = [
  { token: "accent" },
  { token: "attention" },
  { token: "success" },
  { token: "warning" },
  { token: "danger" },
  { token: "text-muted" },
];

const COLOR_KEY = {
  accent: "calendar.color.accent",
  attention: "calendar.color.attention",
  success: "calendar.color.success",
  warning: "calendar.color.warning",
  danger: "calendar.color.danger",
  "text-muted": "calendar.color.textMuted",
} as const;

/** Nome da cor no idioma corrente. */
export const colorLabel = (token: string): string => t(COLOR_KEY[token as keyof typeof COLOR_KEY]);

const KEY = "nxp_calendar_colors";

function readAll(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}") as Record<string, string>;
  } catch {
    return {};
  }
}

/** Token escolhido, ou um padrão estável derivado do índice do calendário. */
export function colorToken(path: string, index: number, serverColor?: string | null): string {
  const valid = (v?: string | null) => (v && CAL_COLORS.some((c) => c.token === v) ? v : undefined);
  return valid(serverColor) ?? valid(readAll()[path]) ?? CAL_COLORS[index % CAL_COLORS.length].token;
}

/** Envia ao engine as cores antigas do localStorage para calendários sem cor no servidor. */
export async function migrateLegacyColors(
  calendars: { path: string; color?: string | null }[],
  save: (path: string, token: string) => Promise<unknown>,
): Promise<boolean> {
  const all = readAll();
  let changed = false;
  for (const c of calendars) {
    const old = all[c.path];
    if (c.color || !old || !CAL_COLORS.some((x) => x.token === old)) continue;
    try { await save(c.path, old); forgetColor(c.path); changed = true; } catch { /* tenta na próxima carga */ }
  }
  return changed;
}

export function forgetColor(path: string): void {
  const all = readAll();
  delete all[path];
  localStorage.setItem(KEY, JSON.stringify(all));
}

export const colorVar = (token: string) => `var(--${token})`;
