// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Schedule model for the CronPicker: friendly presets <-> the schedule strings the
// server accepts (5-field cron, @shorthand, "every N unit", "HH:MM", optional trailing IANA tz).
// Pure functions, no DOM: unit-tested with node.

export type ScheduleSpec =
  | { mode: "minutes"; n: number }
  | { mode: "hourly"; minute: number }
  | { mode: "daily"; hour: number; minute: number }
  | { mode: "weekdays"; hour: number; minute: number }
  | { mode: "weekly"; days: number[]; hour: number; minute: number }
  | { mode: "monthly"; day: number; hour: number; minute: number }
  | { mode: "custom"; expr: string };

const TZ_RE = /^(UTC|GMT|[A-Za-z_]+\/[A-Za-z0-9_+\-/]+)$/;
const INT = /^\d+$/;

export function splitTz(schedule: string): { expr: string; tz: string } {
  const parts = schedule.trim().split(/\s+/);
  const last = parts[parts.length - 1] ?? "";
  if (parts.length > 1 && TZ_RE.test(last)) return { expr: parts.slice(0, -1).join(" "), tz: last };
  return { expr: parts.join(" "), tz: "" };
}

const inRange = (s: string, lo: number, hi: number): number | null => {
  if (!INT.test(s)) return null;
  const v = Number(s);
  return v >= lo && v <= hi ? v : null;
};

export function parseSchedule(schedule: string): { spec: ScheduleSpec; tz: string } {
  const { expr, tz } = splitTz(schedule);
  const custom = { spec: { mode: "custom", expr } as ScheduleSpec, tz };
  const shorthand: Record<string, ScheduleSpec> = {
    "@hourly": { mode: "hourly", minute: 0 },
    "@daily": { mode: "daily", hour: 0, minute: 0 },
    "@midnight": { mode: "daily", hour: 0, minute: 0 },
    "@weekly": { mode: "weekly", days: [0], hour: 0, minute: 0 },
    "@monthly": { mode: "monthly", day: 1, hour: 0, minute: 0 },
  };
  if (shorthand[expr]) return { spec: shorthand[expr], tz };
  const hm = /^(\d{1,2}):(\d{2})$/.exec(expr);
  if (hm) {
    const h = inRange(hm[1], 0, 23), m = inRange(hm[2], 0, 59);
    return h !== null && m !== null ? { spec: { mode: "daily", hour: h, minute: m }, tz } : custom;
  }
  const ev = /^every (\d+) ?(m|min|mins|minute|minutes)$/i.exec(expr);
  if (ev) {
    const n = inRange(ev[1], 1, 59);
    return n !== null ? { spec: { mode: "minutes", n }, tz } : custom;
  }
  const f = expr.split(" ");
  if (f.length !== 5) return custom;
  const [mi, h, dom, mon, dow] = f;
  if (mon !== "*") return custom;
  const step = /^\*\/(\d+)$/.exec(mi);
  if (step && h === "*" && dom === "*" && dow === "*") {
    const n = inRange(step[1], 1, 59);
    return n !== null ? { spec: { mode: "minutes", n }, tz } : custom;
  }
  if (mi === "*" && h === "*" && dom === "*" && dow === "*") return { spec: { mode: "minutes", n: 1 }, tz };
  const minute = inRange(mi, 0, 59);
  if (minute === null) return custom;
  if (h === "*" && dom === "*" && dow === "*") return { spec: { mode: "hourly", minute }, tz };
  const hour = inRange(h, 0, 23);
  if (hour === null) return custom;
  if (dom === "*" && dow === "*") return { spec: { mode: "daily", hour, minute }, tz };
  if (dom === "*" && dow === "1-5") return { spec: { mode: "weekdays", hour, minute }, tz };
  if (dom === "*" && /^[0-7](,[0-7])*$/.test(dow)) {
    const days = [...new Set(dow.split(",").map((d) => Number(d) % 7))].sort((a, b) => a - b);
    return { spec: { mode: "weekly", days, hour, minute }, tz };
  }
  const day = dow === "*" ? inRange(dom, 1, 31) : null;
  if (day !== null) return { spec: { mode: "monthly", day, hour, minute }, tz };
  return custom;
}

export function buildSchedule(spec: ScheduleSpec, tz = ""): string {
  let e: string;
  switch (spec.mode) {
    case "minutes": e = spec.n === 1 ? "* * * * *" : `*/${spec.n} * * * *`; break;
    case "hourly": e = `${spec.minute} * * * *`; break;
    case "daily": e = `${spec.minute} ${spec.hour} * * *`; break;
    case "weekdays": e = `${spec.minute} ${spec.hour} * * 1-5`; break;
    case "weekly": e = `${spec.minute} ${spec.hour} * * ${(spec.days.length ? [...spec.days].sort((a, b) => a - b) : [1]).join(",")}`; break;
    case "monthly": e = `${spec.minute} ${spec.hour} ${spec.day} * *`; break;
    default: e = spec.expr.trim();
  }
  return tz ? `${e} ${tz}` : e;
}

// ---- next runs -------------------------------------------------------------------

function parseField(s: string, lo: number, hi: number): Set<number> | null {
  const out = new Set<number>();
  for (const part of s.split(",")) {
    const m = /^(\*|\d+(?:-\d+)?)(?:\/(\d+))?$/.exec(part);
    if (!m) return null;
    const step = m[2] ? Number(m[2]) : 1;
    if (step < 1) return null;
    let a = lo, b = hi;
    if (m[1] !== "*") {
      const [x, y] = m[1].split("-").map(Number);
      a = x; b = y === undefined ? (m[2] ? hi : x) : y;
    }
    if (a < lo || b > hi || a > b) return null;
    for (let v = a; v <= b; v += step) out.add(v);
  }
  return out;
}

const fmtCache = new Map<string, Intl.DateTimeFormat>();
function parts(ms: number, tz: string) {
  let f = fmtCache.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", {
      timeZone: tz || "UTC", hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric",
      hour: "numeric", minute: "numeric", weekday: "short",
    });
    fmtCache.set(tz, f);
  }
  const o: Record<string, string> = {};
  for (const p of f.formatToParts(new Date(ms))) o[p.type] = p.value;
  const dow = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(o.weekday);
  return { mon: Number(o.month), dom: Number(o.day), hour: Number(o.hour) % 24, min: Number(o.minute), dow };
}

/** Upcoming run times (instants) for a schedule, or null when it cannot be computed here. */
export function nextRuns(schedule: string, count = 5, from: Date = new Date()): Date[] | null {
  const { expr, tz } = splitTz(schedule);
  const { spec } = parseSchedule(schedule);
  if (spec.mode === "minutes" && /^every /i.test(expr)) {
    return Array.from({ length: count }, (_, i) => new Date(from.getTime() + (i + 1) * spec.n * 60_000));
  }
  const norm = spec.mode === "custom" ? expr : buildSchedule(spec);
  const f = norm.split(" ");
  if (f.length !== 5) return null;
  const mi = parseField(f[0], 0, 59), h = parseField(f[1], 0, 23), dom = parseField(f[2], 1, 31);
  const mon = parseField(f[3], 1, 12), dowRaw = parseField(f[4], 0, 7);
  if (!mi || !h || !dom || !mon || !dowRaw) return null;
  const dow = new Set([...dowRaw].map((d) => d % 7));
  const domAny = f[2] === "*", dowAny = f[4] === "*";
  const dayOk = (p: ReturnType<typeof parts>) =>
    domAny && dowAny ? true : domAny ? dow.has(p.dow) : dowAny ? dom.has(p.dom) : dom.has(p.dom) || dow.has(p.dow);
  const out: Date[] = [];
  let t = Math.floor(from.getTime() / 60_000) * 60_000 + 60_000;
  const limit = from.getTime() + 400 * 86_400_000;
  while (out.length < count && t < limit) {
    const p = parts(t, tz);
    if (!mon.has(p.mon) || !dayOk(p)) { t += (24 * 60 - p.hour * 60 - p.min) * 60_000; continue; }
    if (!h.has(p.hour)) { t += (60 - p.min) * 60_000; continue; }
    if (!mi.has(p.min)) { t += 60_000; continue; }
    out.push(new Date(t));
    t += 60_000;
  }
  return out;
}
