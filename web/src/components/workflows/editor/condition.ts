// ConditionBuilder model: rows <-> the safe `run_if` expression subset the engine accepts
// (see core workflows/expr.py). Anything outside the generated subset is "advanced".

export type Op = "eq" | "ne" | "gt" | "gte" | "lt" | "lte" | "contains" | "not_contains" | "empty" | "not_empty";
export interface Row { path: string; op: Op; value: string }
export interface Condition { join: "and" | "or"; rows: Row[] }

export const OPS: Op[] = ["eq", "ne", "gt", "gte", "lt", "lte", "contains", "not_contains", "empty", "not_empty"];
export const NO_VALUE: Op[] = ["empty", "not_empty"];

const PATH_RE = /^(payload|trigger)(\.[A-Za-z_][A-Za-z0-9_]*)+$/;
const CMP: Record<string, Op> = { "==": "eq", "!=": "ne", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte" };
const SYM = Object.fromEntries(Object.entries(CMP).map(([k, v]) => [v, k])) as Record<string, string>;

export const isPath = (p: string) => PATH_RE.test(p);

/** A value typed by the user as a literal: numbers/true/false/null stay bare, the rest is quoted. */
export function literal(v: string): string {
  const s = v.trim();
  if (/^-?\d+(\.\d+)?$/.test(s) || s === "true" || s === "false" || s === "null") return s;
  return `'${v.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'`;
}

function unliteral(src: string): string | null {
  const s = src.trim();
  if (/^-?\d+(\.\d+)?$/.test(s) || s === "true" || s === "false" || s === "null") return s;
  const m = /^'((?:[^'\\]|\\.)*)'$/.exec(s);
  return m ? m[1].replace(/\\(['\\])/g, "$1") : null;
}

export function rowToExpr(r: Row): string {
  switch (r.op) {
    case "empty": return `${r.path} is null`;
    case "not_empty": return `${r.path} is not null`;
    case "contains": return `${literal(r.value)} in ${r.path}`;
    case "not_contains": return `${literal(r.value)} not in ${r.path}`;
    default: return `${r.path} ${SYM[r.op]} ${literal(r.value)}`;
  }
}

export function toExpression(c: Condition): string {
  // a row still being filled in (no field, or a comparison with no value yet) is not part of the condition
  return c.rows.filter((r) => isPath(r.path) && (NO_VALUE.includes(r.op) || r.value !== "")).map(rowToExpr).join(` ${c.join} `);
}

/** Split on top-level and/or (outside quotes). null = mixed operators, parentheses or `not`. */
function splitTop(src: string): { join: "and" | "or"; parts: string[] } | null {
  const parts: string[] = [];
  let join: "and" | "or" | null = null;
  let buf = "", q = false;
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (q) { buf += ch; if (ch === "\\") buf += src[++i] ?? ""; else if (ch === "'") q = false; continue; }
    if (ch === "'") { q = true; buf += ch; continue; }
    if (ch === "(" || ch === ")") return null;
    const m = /^ (and|or) /.exec(src.slice(i));
    if (m) {
      if (join && join !== m[1]) return null;
      join = m[1] as "and" | "or";
      parts.push(buf); buf = ""; i += m[0].length - 1; continue;
    }
    buf += ch;
  }
  parts.push(buf);
  return { join: join ?? "and", parts };
}

const LIT = "(-?\\d+(?:\\.\\d+)?|true|false|null|'(?:[^'\\\\]|\\\\.)*')";
const P = "((?:payload|trigger)(?:\\.[A-Za-z_][A-Za-z0-9_]*)+)";

export function parseRow(src: string): Row | null {
  const s = src.trim();
  let m = new RegExp(`^${P} is (not )?null$`).exec(s);
  if (m) return { path: m[1], op: m[2] ? "not_empty" : "empty", value: "" };
  m = new RegExp(`^${LIT} (not )?in ${P}$`).exec(s);
  if (m) { const v = unliteral(m[1]); return v === null ? null : { path: m[3], op: m[2] ? "not_contains" : "contains", value: v }; }
  m = new RegExp(`^${P} (==|!=|>=|<=|>|<) ${LIT}$`).exec(s);
  if (m) { const v = unliteral(m[3]); return v === null ? null : { path: m[1], op: CMP[m[2]], value: v }; }
  return null;
}

/** Rows for an existing expression, or null when it needs the advanced field. Empty = no condition. */
export function fromExpression(src: string | undefined | null): Condition | null {
  const text = (src ?? "").trim();
  if (!text) return { join: "and", rows: [] };
  const top = splitTop(text);
  if (!top) return null;
  const rows: Row[] = [];
  for (const p of top.parts) {
    const r = parseRow(p);
    if (!r) return null;
    rows.push(r);
  }
  return { join: top.join, rows };
}
