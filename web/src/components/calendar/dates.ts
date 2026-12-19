// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Calendar date utilities. The first day of the week and the day names come from `Intl`. */
import { LOCALES, fmtDate, fmtTime as fmtLocaleTime, getLang } from "../../i18n";

/** First day of the week in the current language, in `Date.getDay()` format (0 = Sunday). */
export function weekStartDay(): number {
  const loc = new Intl.Locale(LOCALES[getLang()]) as Intl.Locale & {
    getWeekInfo?: () => { firstDay: number };
    weekInfo?: { firstDay: number };
  };
  const info = loc.getWeekInfo?.() ?? loc.weekInfo;
  if (info) return info.firstDay % 7; // Intl: 1 = segunda … 7 = domingo
  return loc.region === "US" ? 0 : 1;
}

/** Short weekday name of `d` ("seg", "Mon", "lun"). */
export const dowShort = (d: Date): string => fmtDate(d, { weekday: "short" }).replace(/\.$/, "");

const pad = (n: number) => String(n).padStart(2, "0");

/** "2026-04-27T13:00:00Z" or "2026-04-27" (local midnight). */
export function parseEventDate(value: string): Date {
  if (!value) return new Date(NaN);
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [y, m, d] = value.split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  return new Date(value);
}

export function toIsoUtc(d: Date): string {
  return d.toISOString().replace(/\.\d{3}Z$/, "Z");
}

export function toDateKey(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Para <input type="datetime-local">. */
export function toLocalInput(d: Date): string {
  return `${toDateKey(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function startOfDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

export function addDays(d: Date, n: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, d.getHours(), d.getMinutes());
}

export function addMonths(d: Date, n: number): Date {
  const first = new Date(d.getFullYear(), d.getMonth() + n, 1);
  const last = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
  return new Date(first.getFullYear(), first.getMonth(), Math.min(d.getDate(), last));
}

export function startOfWeek(d: Date): Date {
  return addDays(startOfDay(d), -((d.getDay() - weekStartDay() + 7) % 7));
}

/** The 7 days of the week of `ref`, in the current language's order. */
export function weekDays(ref: Date = new Date()): Date[] {
  const s = startOfWeek(ref);
  return Array.from({ length: 7 }, (_, i) => addDays(s, i));
}

export function isSameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

export type ViewMode = "month" | "week" | "day";

/** Window [from, to) visible for the view and the reference date. */
export function viewWindow(mode: ViewMode, ref: Date): { from: Date; to: Date } {
  if (mode === "month") {
    const from = startOfWeek(new Date(ref.getFullYear(), ref.getMonth(), 1));
    return { from, to: addDays(from, 42) };
  }
  if (mode === "week") {
    const from = startOfWeek(ref);
    return { from, to: addDays(from, 7) };
  }
  const from = startOfDay(ref);
  return { from, to: addDays(from, 1) };
}

export function shiftView(mode: ViewMode, ref: Date, dir: 1 | -1): Date {
  if (mode === "month") return addMonths(ref, dir);
  return addDays(ref, dir * (mode === "week" ? 7 : 1));
}

export function viewLabel(mode: ViewMode, ref: Date): string {
  if (mode === "month") return fmtDate(ref, { month: "long", year: "numeric" });
  if (mode === "day") return fmtDate(ref, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const s = startOfWeek(ref);
  const e = addDays(s, 6);
  const sameMonth = s.getMonth() === e.getMonth();
  const a = fmtDate(s, sameMonth ? { day: "numeric" } : { day: "numeric", month: "short" });
  const b = fmtDate(e, { day: "numeric", month: "short", year: "numeric" });
  return `${a} – ${b}`;
}

export function fmtTime(d: Date): string {
  return fmtLocaleTime(d);
}

/** Effective start of the displayed occurrence. */
export function occurrenceDate(ev: { start: string; occurrence_start?: string }): Date {
  return parseEventDate(ev.occurrence_start ?? ev.start);
}
