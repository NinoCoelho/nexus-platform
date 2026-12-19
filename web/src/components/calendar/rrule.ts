// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Recorrência RRULE (FREQ/INTERVAL/BYDAY) — mesmos presets do nexus original,
 * rotulados no idioma corrente. O que o seletor não decodifica vira "personalizado".
 */
import { t } from "../../i18n";

export type RepeatPreset = "never" | "daily" | "weekday" | "weekly" | "biweekly" | "monthly" | "yearly" | "custom";
export type RepeatFreq = "DAILY" | "WEEKLY" | "MONTHLY" | "YEARLY";

export interface CustomRepeat {
  freq: RepeatFreq;
  interval: number;
  byday: string[];
}

export const REPEAT_PRESETS: RepeatPreset[] = ["never", "daily", "weekday", "weekly", "biweekly", "monthly", "yearly", "custom"];

export const presetLabel = (p: RepeatPreset): string => t(`calendar.repeat.${p}`);

/** Códigos RRULE por índice de `Date.getDay()` (0 = domingo); o rótulo vem do `Intl`. */
export const WEEKDAY_CODES = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"];

export const FREQS: RepeatFreq[] = ["DAILY", "WEEKLY", "MONTHLY", "YEARLY"];

const FREQ_UNIT = { DAILY: "day", WEEKLY: "week", MONTHLY: "month", YEARLY: "year" } as const;

/** Unidade da frequência ("dia"/"dias"…) concordando com `n`. */
export const freqLabel = (f: RepeatFreq, n: number): string => t(`calendar.repeat.${FREQ_UNIT[f]}`, { n });

const DEFAULT_CUSTOM: CustomRepeat = { freq: "WEEKLY", interval: 1, byday: [] };

export function customToRRule(c: CustomRepeat): string {
  const parts = [`FREQ=${c.freq}`];
  if (c.interval > 1) parts.push(`INTERVAL=${c.interval}`);
  if (c.freq === "WEEKLY" && c.byday.length > 0) parts.push(`BYDAY=${c.byday.join(",")}`);
  return parts.join(";");
}

export function presetToRRule(p: RepeatPreset, custom: CustomRepeat = DEFAULT_CUSTOM): string {
  switch (p) {
    case "never": return "";
    case "daily": return "FREQ=DAILY";
    case "weekday": return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR";
    case "weekly": return "FREQ=WEEKLY";
    case "biweekly": return "FREQ=WEEKLY;INTERVAL=2";
    case "monthly": return "FREQ=MONTHLY";
    case "yearly": return "FREQ=YEARLY";
    case "custom": return customToRRule(custom);
  }
}

export function rruleToPreset(rrule: string | null | undefined): { preset: RepeatPreset; custom: CustomRepeat } {
  const norm = (rrule ?? "").trim().toUpperCase();
  const base = { ...DEFAULT_CUSTOM };
  if (!norm) return { preset: "never", custom: base };
  for (const p of ["daily", "weekday", "weekly", "biweekly", "monthly", "yearly"] as const) {
    if (presetToRRule(p) === norm) return { preset: p, custom: base };
  }
  const parts: Record<string, string> = {};
  for (const seg of norm.split(";")) {
    const [k, v] = seg.split("=");
    if (k && v !== undefined) parts[k] = v;
  }
  const freq = (["DAILY", "WEEKLY", "MONTHLY", "YEARLY"] as const).find((f) => f === parts.FREQ) ?? "WEEKLY";
  const interval = parts.INTERVAL ? Math.max(1, parseInt(parts.INTERVAL, 10) || 1) : 1;
  const byday = parts.BYDAY ? parts.BYDAY.split(",").filter(Boolean) : [];
  return { preset: "custom", custom: { freq, interval, byday } };
}

/** Rótulo curto para exibir a recorrência de um evento. */
export function describeRRule(rrule: string | null | undefined): string {
  const { preset, custom } = rruleToPreset(rrule);
  if (preset === "never") return "";
  if (preset !== "custom") return presetLabel(preset);
  return t("calendar.repeat.describe", { n: custom.interval, unit: freqLabel(custom.freq, custom.interval) });
}
