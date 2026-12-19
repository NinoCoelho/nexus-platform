// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Dates, numbers and sizes in the current language. Replaces the `toLocale*`/`Intl.*`
 * calls hard-wired to pt-BR scattered across the interface. */
import { LOCALES } from "./config";
import { getLang } from "./t";

const locale = () => LOCALES[getLang()];

export const fmtDate = (d: Date | number | string, o: Intl.DateTimeFormatOptions = { dateStyle: "medium" }): string =>
  new Intl.DateTimeFormat(locale(), o).format(new Date(d));

export const fmtTime = (d: Date | number | string, o: Intl.DateTimeFormatOptions = { timeStyle: "short" }): string =>
  new Intl.DateTimeFormat(locale(), o).format(new Date(d));

export const fmtDateTime = (d: Date | number | string): string =>
  new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" }).format(new Date(d));

export const fmtNumber = (n: number, o?: Intl.NumberFormatOptions): string =>
  new Intl.NumberFormat(locale(), o).format(n);

export const fmtCurrency = (n: number, currency = "USD", digits = 2): string =>
  new Intl.NumberFormat(locale(), {
    style: "currency", currency, minimumFractionDigits: digits, maximumFractionDigits: digits,
  }).format(n);

export function fmtBytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${fmtNumber(v, { maximumFractionDigits: i === 0 ? 0 : 1 })} ${units[i]}`;
}

/** "há 5 min" / "5 min ago" / "hace 5 min" (and "ontem"/"yesterday"/"ayer" with numeric:auto). */
export function fmtRelative(d: Date | number | string, now = Date.now()): string {
  const diff = new Date(d).getTime() - now;
  const abs = Math.abs(diff);
  const rtf = new Intl.RelativeTimeFormat(locale(), { numeric: "auto", style: "short" });
  if (abs < 60_000) return rtf.format(Math.round(diff / 1000), "second");
  if (abs < 3_600_000) return rtf.format(Math.round(diff / 60_000), "minute");
  if (abs < 86_400_000) return rtf.format(Math.round(diff / 3_600_000), "hour");
  return rtf.format(Math.round(diff / 86_400_000), "day");
}
