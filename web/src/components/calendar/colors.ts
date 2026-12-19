// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Per-calendar color. Lives in the engine (calendar `color` field); we store the
 * theme token name (never a hex), so the color follows light/dark.
 * localStorage is legacy only: old values migrate to the engine once
 * (see `migrateLegacyColors`) and stay as a fallback until that happens.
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

/** Chosen token, or a stable default derived from the calendar index. */
export function colorToken(path: string, index: number, serverColor?: string | null): string {
  const valid = (v?: string | null) => (v && CAL_COLORS.some((c) => c.token === v) ? v : undefined);
  return valid(serverColor) ?? valid(readAll()[path]) ?? CAL_COLORS[index % CAL_COLORS.length].token;
}

/** Sends the old localStorage colors to the engine for calendars without a server-side color. */
export async function migrateLegacyColors(
  calendars: { path: string; color?: string | null }[],
  save: (path: string, token: string) => Promise<unknown>,
): Promise<boolean> {
  const all = readAll();
  let changed = false;
  for (const c of calendars) {
    const old = all[c.path];
    if (c.color || !old || !CAL_COLORS.some((x) => x.token === old)) continue;
    try { await save(c.path, old); forgetColor(c.path); changed = true; } catch { /* retry on next load */ }
  }
  return changed;
}

export function forgetColor(path: string): void {
  const all = readAll();
  delete all[path];
  localStorage.setItem(KEY, JSON.stringify(all));
}

export const colorVar = (token: string) => `var(--${token})`;
