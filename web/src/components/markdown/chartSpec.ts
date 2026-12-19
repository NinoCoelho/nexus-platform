// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Parser do spec de ```chart (JSON ou YAML simples) — portado de nexus/ui ChartBlock.tsx. */

export type ChartType = "bar" | "stacked-bar" | "line" | "area" | "pie" | "scatter";
export const CHART_TYPES: ChartType[] = ["bar", "stacked-bar", "line", "area", "pie", "scatter"];

export interface DataPoint {
  x: string;
  y: number;
}

export interface ChartSpec {
  type?: ChartType;
  /** `table` → data comes from the GFM table immediately preceding it in the document. */
  from?: string;
  /** Columns (or `count`/`sum:X`/`avg:X` aggregation) when `from: table`. */
  ys?: string[];
  title?: string;
  x?: string;
  y?: string;
  data?: unknown[];
  /** Parallel-array form: list of x-axis labels. */
  xValues?: unknown[];
  /** Parallel-array form: list of y-axis values. */
  yValues?: unknown[];
  /** Series name when y was given as `y: { <label>: [...] }`. */
  ySeriesLabel?: string;
  xLabel?: string;
  yLabel?: string;
}

function normType(v: unknown): ChartType | undefined {
  if (typeof v !== "string") return undefined;
  const t = v.trim().toLowerCase().replace(/[_ ]/g, "-");
  const alias: Record<string, ChartType> = { stacked: "stacked-bar", stackedbar: "stacked-bar", "bar-stacked": "stacked-bar", donut: "pie", doughnut: "pie", "scatter-plot": "scatter" };
  const r = alias[t] ?? t;
  return (CHART_TYPES as string[]).includes(r) ? (r as ChartType) : undefined;
}

// LLM-authored widgets sometimes spell these as JSON with `chartType`,
// `xField`, `yField` instead of the YAML `type` / `x` / `y` we document.
// Accept both rather than failing silently with "No data points to chart".
export function normalizeSpec(raw: unknown): ChartSpec {
  if (!raw || typeof raw !== "object") return {};
  const r = raw as Record<string, unknown>;
  const pick = <T,>(...keys: string[]): T | undefined => {
    for (const k of keys) {
      const v = r[k];
      if (v !== undefined && v !== null) return v as T;
    }
    return undefined;
  };
  const xRaw = pick<unknown>("x", "xField", "xKey", "xAxis");
  const yRaw = pick<unknown>("y", "yField", "yKey", "yAxis");
  const fromRaw = pick<unknown>("from", "source");
  const spec: ChartSpec = {
    type: normType(pick<unknown>("type", "chartType", "kind")),
    from: typeof fromRaw === "string" ? fromRaw.trim().toLowerCase() : undefined,
    title: pick<string>("title"),
    data: pick<unknown[]>("data", "rows", "points"),
    xLabel: pick<string>("xLabel", "x_label", "xAxisLabel"),
    yLabel: pick<string>("yLabel", "y_label", "yAxisLabel"),
  };
  if (typeof xRaw === "string") spec.x = xRaw;
  else if (Array.isArray(xRaw)) spec.xValues = xRaw;
  if (typeof yRaw === "string") { spec.y = yRaw; if (spec.from === "table") spec.ys = yRaw.split("+").map((v) => v.trim()).filter(Boolean); }
  else if (Array.isArray(yRaw) && spec.from === "table") spec.ys = yRaw.map(String);
  else if (Array.isArray(yRaw)) spec.yValues = yRaw;
  else if (yRaw && typeof yRaw === "object") {
    // Single-series dict form, e.g. `y: { Visits: [...] }`. Multi-series
    // charts aren't supported yet — pick the first array value and use its
    // key as the y-axis label.
    for (const [k, v] of Object.entries(yRaw as Record<string, unknown>)) {
      if (Array.isArray(v)) {
        spec.yValues = v;
        spec.ySeriesLabel = k;
        break;
      }
    }
  }
  return spec;
}

// ── YAML parser (tiny, no dep) ──────────────────────────────────────────────

function parseScalar(raw: string): unknown {
  const v = raw.trim();
  if (v === "") return "";
  if (v === "true") return true;
  if (v === "false") return false;
  if (v === "null" || v === "~") return null;
  if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) {
    return v.slice(1, -1);
  }
  const num = Number(v);
  return Number.isFinite(num) && /^-?\d/.test(v) ? num : v;
}

function parseInlineObject(src: string): Record<string, unknown> | null {
  const inner = src.trim().replace(/^\{|\}$/g, "").trim();
  if (!inner) return {};
  const out: Record<string, unknown> = {};
  const parts: string[] = [];
  let depth = 0;
  let buf = "";
  for (const ch of inner) {
    if (ch === "," && depth === 0) { parts.push(buf); buf = ""; continue; }
    if (ch === "{" || ch === "[") depth++;
    if (ch === "}" || ch === "]") depth--;
    buf += ch;
  }
  if (buf.trim()) parts.push(buf);
  for (const p of parts) {
    const idx = p.indexOf(":");
    if (idx < 0) return null;
    const key = p.slice(0, idx).trim().replace(/^["']|["']$/g, "");
    out[key] = parseScalar(p.slice(idx + 1));
  }
  return out;
}

// Flow sequence — `[a, b, c]`. JSON.parse handles the strict case ([1, 2, 3])
// fast; the manual fallback covers unquoted YAML tokens (`[2023-10, 2023-11]`)
// that JSON rejects. Bracket depth is tracked so nested structures don't get
// split on the wrong comma.
function parseInlineArray(src: string): unknown[] {
  try {
    const parsed = JSON.parse(src);
    if (Array.isArray(parsed)) return parsed;
  } catch {
    // fall through
  }
  const inner = src.trim().replace(/^\[|\]$/g, "");
  if (!inner.trim()) return [];
  const parts: string[] = [];
  let depth = 0;
  let buf = "";
  for (const ch of inner) {
    if (ch === "," && depth === 0) { parts.push(buf); buf = ""; continue; }
    if (ch === "{" || ch === "[") depth++;
    else if (ch === "}" || ch === "]") depth--;
    buf += ch;
  }
  parts.push(buf);
  return parts.map((p) => parseScalar(p));
}

export function parseSimpleYaml(text: string): unknown {
  const lines = text.split("\n");
  const result: Record<string, unknown> = {};
  // A `key:` with empty value opens a *container* whose shape is decided
  // by the first indented child: `- foo` → list, `subkey: …` → mapping.
  let pendingKey: string | null = null;
  let currentList: unknown[] | null = null;
  let currentItem: Record<string, unknown> | null = null;
  let currentMap: Record<string, unknown> | null = null;
  let listBaseIndent = -1;
  let mapBaseIndent = -1;

  const flushItem = () => {
    if (currentItem && currentList) currentList.push(currentItem);
    currentItem = null;
  };
  const closeContainer = () => {
    flushItem();
    pendingKey = null;
    currentList = null;
    currentMap = null;
    listBaseIndent = -1;
    mapBaseIndent = -1;
  };
  const setKeyVal = (target: Record<string, unknown>, key: string, raw: string): void => {
    const trimVal = raw.trim();
    if (trimVal.startsWith("[")) target[key] = parseInlineArray(trimVal);
    else target[key] = parseScalar(trimVal);
  };

  for (const raw of lines) {
    if (!raw.trim() || raw.trim().startsWith("#")) continue;
    const indent = raw.match(/^(\s*)/)?.[1].length ?? 0;
    const line = raw.trim();

    // Container shape lazily decided on first child of a `pendingKey:`.
    if (pendingKey && currentList === null && currentMap === null) {
      if (line.startsWith("-")) {
        currentList = [];
        result[pendingKey] = currentList;
        listBaseIndent = indent;
      } else if (/^[\w-]+\s*:/.test(line)) {
        currentMap = {};
        result[pendingKey] = currentMap;
        mapBaseIndent = indent;
      }
    }

    if (line.startsWith("-") && currentList) {
      if (indent >= listBaseIndent) {
        flushItem();
        const content = line.replace(/^-\s*/, "");
        if (content.startsWith("{")) {
          const obj = parseInlineObject(content);
          if (obj) currentList.push(obj);
          continue;
        }
        const m = content.match(/^([\w-]+)\s*:\s*(.*)$/);
        if (m) {
          currentItem = {};
          currentItem[m[1]] = parseScalar(m[2]);
        } else {
          // Bare scalar list item, e.g. `- Completed` or `- 47`.
          currentList.push(parseScalar(content));
        }
        continue;
      }
      closeContainer();
    }

    if (currentItem && currentList && indent > listBaseIndent) {
      const m = line.match(/^([\w-]+)\s*:\s*(.*)$/);
      if (m) currentItem[m[1]] = parseScalar(m[2]);
      continue;
    }

    if (currentMap && indent >= mapBaseIndent) {
      const m = line.match(/^([\w-]+)\s*:\s*(.*)$/);
      if (m) {
        setKeyVal(currentMap, m[1], m[2]);
        continue;
      }
    }

    // De-dent past any open container before reading the next top-level key.
    if (
      (currentList || currentMap) &&
      indent <= Math.max(listBaseIndent, mapBaseIndent)
    ) {
      closeContainer();
    }

    const m = line.match(/^([\w-]+)\s*:\s*(.*)$/);
    if (!m) continue;
    const [, key, val] = m;
    const trimVal = val.trim();

    if (trimVal === "" || trimVal === "|") {
      pendingKey = key;
    } else {
      setKeyVal(result, key, val);
    }
  }
  closeContainer();
  return result;
}

export function coerceDataPoints(raw: unknown, xKey?: string, yKey?: string): DataPoint[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    if (typeof item !== "object" || item === null) return [];
    const obj = item as Record<string, unknown>;
    const xVal = obj[xKey ?? "x"] ?? obj["x"] ?? obj["label"] ?? obj["name"];
    const yVal = obj[yKey ?? "y"] ?? obj["y"] ?? obj["value"] ?? obj["count"] ?? 0;
    const x = xVal == null ? "" : String(xVal);
    const y = Number(yVal);
    if (!Number.isFinite(y)) return [];
    return [{ x, y }];
  });
}

// Parallel-arrays path: spec.xValues = [labels], spec.yValues = [values].
// Lengths are zipped to the shorter side rather than rejected — the agent
// occasionally emits more labels than values and we'd rather plot what we
// can than show "No data points to chart".
export function pairParallel(xs: unknown[], ys: unknown[]): DataPoint[] {
  const n = Math.min(xs.length, ys.length);
  const out: DataPoint[] = [];
  for (let i = 0; i < n; i++) {
    const y = Number(ys[i]);
    if (!Number.isFinite(y)) continue;
    out.push({ x: xs[i] == null ? "" : String(xs[i]), y });
  }
  return out;
}


export function parseSpec(code: string): ChartSpec {
  const trimmed = code.trim();
  if (trimmed.startsWith("{")) {
    try {
      return normalizeSpec(JSON.parse(trimmed));
    } catch {
      // falls back to YAML
    }
  }
  return normalizeSpec(parseSimpleYaml(code));
}

export function specPoints(spec: ChartSpec): DataPoint[] {
  return spec.xValues && spec.yValues
    ? pairParallel(spec.xValues, spec.yValues)
    : coerceDataPoints(spec.data, spec.x, spec.y);
}

// ── Charts bound to markdown tables (`from: table`) ─────────────────────

export interface MdTable {
  headers: string[];
  rows: string[][];
  /** Lines (0-based) of the header and of the table's last row in the source text. */
  startLine: number;
  endLine: number;
}

const SEP = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})/;

function splitRow(line: string): string[] {
  let t = line.trim();
  if (t.startsWith("|")) t = t.slice(1);
  if (t.endsWith("|") && !t.endsWith("\\|")) t = t.slice(0, -1);
  return t.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

/** Extracts GFM tables from the markdown (ignores code fences). */
export function parseTables(source: string): MdTable[] {
  const lines = source.split("\n");
  const out: MdTable[] = [];
  let fence: string | null = null;
  for (let i = 0; i < lines.length; i++) {
    const m = FENCE_RE.exec(lines[i]);
    if (m) {
      if (!fence) fence = m[1];
      else if (m[1][0] === fence[0] && m[1].length >= fence.length) fence = null;
      continue;
    }
    if (fence || !lines[i].includes("|") || i + 1 >= lines.length || !lines[i + 1].includes("-") || !SEP.test(lines[i + 1])) continue;
    const headers = splitRow(lines[i]);
    const rows: string[][] = [];
    let j = i + 2;
    while (j < lines.length && lines[j].trim() && lines[j].includes("|")) { rows.push(splitRow(lines[j])); j++; }
    out.push({ headers, rows, startLine: i, endLine: j - 1 });
    i = j - 1;
  }
  return out;
}

/** Table immediately before line `line` (only blank lines between them). */
export function tableBefore(tables: MdTable[], lines: string[], line: number): MdTable | null {
  for (let k = tables.length - 1; k >= 0; k--) {
    const t = tables[k];
    if (t.endLine >= line) continue;
    for (let i = t.endLine + 1; i < line; i++) if (lines[i]?.trim()) return null;
    return t;
  }
  return null;
}

export function toNumber(raw: string | undefined): number | null {
  if (raw == null) return null;
  let s = raw.replace(/[^\d.,\-+eE]/g, "");
  if (!/\d/.test(s)) return null;
  const lastComma = s.lastIndexOf(","), lastDot = s.lastIndexOf(".");
  if (lastComma > lastDot) s = s.replace(/\./g, "").replace(",", "."); // 1.234,56
  else s = s.replace(/,/g, "");
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

export interface TableSeries {
  /** Rows ready for recharts: `{ x, [series]: number }`. */
  data: Record<string, string | number>[];
  series: string[];
}

function colIndex(t: MdTable, name: string): number {
  const n = name.trim().toLowerCase();
  return t.headers.findIndex((h) => h.trim().toLowerCase() === n);
}

/** Resolves x / y(s) of a `from: table` spec against the table. Throws Error if columns do not exist. */
export function tableSeries(spec: ChartSpec, t: MdTable): TableSeries {
  if (!spec.x) throw new Error("`x` ausente");
  const xi = colIndex(t, spec.x);
  if (xi < 0) throw new Error(`column "${spec.x}" does not exist in the table`);
  const ys = spec.ys?.length ? spec.ys : [];
  if (!ys.length) throw new Error("`y` ausente");
  const agg = /^(count|sum|avg):?(.*)$/i.exec(ys[0]);
  if (agg && (agg[1].toLowerCase() === "count" || agg[2])) {
    const kind = agg[1].toLowerCase();
    const vi = kind === "count" ? -1 : colIndex(t, agg[2]);
    if (kind !== "count" && vi < 0) throw new Error(`column "${agg[2]}" does not exist in the table`);
    const groups = new Map<string, { sum: number; n: number }>();
    for (const r of t.rows) {
      const key = r[xi] ?? "";
      const g = groups.get(key) ?? { sum: 0, n: 0 };
      const v = kind === "count" ? 1 : toNumber(r[vi]);
      if (v == null) continue;
      g.sum += v; g.n += 1;
      groups.set(key, g);
    }
    const name = kind === "count" ? "count" : `${kind}(${t.headers[vi]})`;
    return { series: [name], data: [...groups].map(([x, g]) => ({ x, [name]: kind === "avg" ? g.sum / g.n : g.sum })) };
  }
  const yi = ys.map((y) => {
    const i = colIndex(t, y);
    if (i < 0) throw new Error(`column "${y}" does not exist in the table`);
    return i;
  });
  const series = yi.map((i) => t.headers[i]);
  const data = t.rows.map((r) => {
    const row: Record<string, string | number> = { x: r[xi] ?? "" };
    yi.forEach((i, k) => { const v = toNumber(r[i]); if (v != null) row[series[k]] = v; });
    return row;
  }).filter((row) => series.some((s) => s in row));
  return { series, data };
}

export interface ChartProposal {
  type: ChartType;
  x: string;
  y: string[];
  title: string;
  why?: string;
}

/** ```chart `from: table` block (no data) that goes right below the table. */
export function buildChartFence(p: ChartProposal): string {
  const q = (v: string) => (/[:#\[\]{},"']|^\s|\s$/.test(v) ? JSON.stringify(v) : v);
  const lines = ["```chart", "from: table", `type: ${p.type}`, `x: ${q(p.x)}`, `y: ${JSON.stringify(p.y)}`];
  if (p.title) lines.push(`title: ${q(p.title)}`);
  lines.push("```");
  return lines.join("\n");
}

/** Inserts `fences` right after the table's last row (blank line before/after). */
export function insertAfterTable(text: string, table: Pick<MdTable, "endLine">, fences: string[]): string {
  const lines = text.split("\n");
  lines.splice(table.endLine + 1, 0, "", fences.join("\n\n"), ...(lines[table.endLine + 1]?.trim() ? [""] : []));
  return lines.join("\n");
}
