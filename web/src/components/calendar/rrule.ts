/**
 * Recorrência RRULE (FREQ/INTERVAL/BYDAY) — mesmos presets do nexus original,
 * rotulados em português. O que o seletor não decodifica vira "personalizado".
 */

export type RepeatPreset = "never" | "daily" | "weekday" | "weekly" | "biweekly" | "monthly" | "yearly" | "custom";
export type RepeatFreq = "DAILY" | "WEEKLY" | "MONTHLY" | "YEARLY";

export interface CustomRepeat {
  freq: RepeatFreq;
  interval: number;
  byday: string[];
}

export const REPEAT_PRESETS: { value: RepeatPreset; label: string }[] = [
  { value: "never", label: "Não repete" },
  { value: "daily", label: "Todo dia" },
  { value: "weekday", label: "Dias úteis" },
  { value: "weekly", label: "Toda semana" },
  { value: "biweekly", label: "A cada 2 semanas" },
  { value: "monthly", label: "Todo mês" },
  { value: "yearly", label: "Todo ano" },
  { value: "custom", label: "Personalizado…" },
];

export const WEEKDAYS = [
  { code: "MO", label: "seg" },
  { code: "TU", label: "ter" },
  { code: "WE", label: "qua" },
  { code: "TH", label: "qui" },
  { code: "FR", label: "sex" },
  { code: "SA", label: "sáb" },
  { code: "SU", label: "dom" },
];

export const FREQ_LABEL: Record<RepeatFreq, [string, string]> = {
  DAILY: ["dia", "dias"],
  WEEKLY: ["semana", "semanas"],
  MONTHLY: ["mês", "meses"],
  YEARLY: ["ano", "anos"],
};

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
  if (preset !== "custom") return REPEAT_PRESETS.find((p) => p.value === preset)!.label;
  const [one, many] = FREQ_LABEL[custom.freq];
  return `A cada ${custom.interval > 1 ? `${custom.interval} ${many}` : one}`;
}
