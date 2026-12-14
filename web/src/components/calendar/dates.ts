/** Utilitários de data do calendário. Semana começa na segunda (pt-BR). */

export const DOW_SHORT = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];

const pad = (n: number) => String(n).padStart(2, "0");

/** "2026-04-27T13:00:00Z" ou "2026-04-27" (meia-noite local). */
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
  return addDays(startOfDay(d), -((d.getDay() + 6) % 7));
}

export function isSameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

export type ViewMode = "month" | "week" | "day";

/** Janela [from, to) visível para a visão e a data de referência. */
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
  if (mode === "month") return ref.toLocaleDateString("pt-BR", { month: "long", year: "numeric" });
  if (mode === "day") return ref.toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const s = startOfWeek(ref);
  const e = addDays(s, 6);
  const sameMonth = s.getMonth() === e.getMonth();
  const a = s.toLocaleDateString("pt-BR", sameMonth ? { day: "numeric" } : { day: "numeric", month: "short" });
  const b = e.toLocaleDateString("pt-BR", { day: "numeric", month: "short", year: "numeric" });
  return `${a} – ${b}`;
}

export function fmtTime(d: Date): string {
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Início efetivo da ocorrência exibida. */
export function occurrenceDate(ev: { start: string; occurrence_start?: string }): Date {
  return parseEventDate(ev.occurrence_start ?? ev.start);
}
