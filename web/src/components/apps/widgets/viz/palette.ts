// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { t, fmtNumber } from "../../../../i18n";

// Cores definidas em widgets.css (--aw-c1..8), com variantes para tema claro e escuro.
export const CHART_PALETTE = [
  "var(--aw-c1)",
  "var(--aw-c2)",
  "var(--aw-c3)",
  "var(--aw-c4)",
  "var(--aw-c5)",
  "var(--aw-c6)",
  "var(--aw-c7)",
  "var(--aw-c8)",
];

export const AXIS_TICK = { fontSize: 11, fill: "var(--text-muted)" };
export const AXIS_LINE = { stroke: "var(--border)" };

export function formatNumber(value: number): string {
  if (value == null || Number.isNaN(value)) return "—";
  const abs = Math.abs(value);
  const compact = (n: number, suffix: string) =>
    `${fmtNumber(n, { maximumFractionDigits: 1, minimumFractionDigits: 1 })} ${suffix}`;
  if (abs >= 1_000_000_000) return compact(value / 1_000_000_000, t("apps.num.billion"));
  if (abs >= 1_000_000) return compact(value / 1_000_000, t("apps.num.million"));
  if (abs >= 1_000) return compact(value / 1_000, t("apps.num.thousand"));
  if (Number.isInteger(value)) return fmtNumber(value);
  return fmtNumber(value, { maximumFractionDigits: 2, minimumFractionDigits: 2 });
}

export function formatValue(value: unknown, numberFormat?: string): string {
  if (value == null) return "—";
  if (typeof value !== "number") return String(value);
  if (numberFormat === "currency") return `R$ ${formatNumber(value)}`;
  if (numberFormat === "percent") return `${fmtNumber(value, { maximumFractionDigits: 1, minimumFractionDigits: 1 })}%`;
  return formatNumber(value);
}
