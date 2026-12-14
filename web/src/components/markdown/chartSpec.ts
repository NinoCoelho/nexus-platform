/** Parser do spec de ```chart (JSON ou YAML simples) — portado de nexus/ui ChartBlock.tsx. */

export interface DataPoint {
  x: string;
  y: number;
}

export interface ChartSpec {
  type?: "bar" | "line" | "pie";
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
  const spec: ChartSpec = {
    type: pick<ChartSpec["type"]>("type", "chartType", "kind"),
    title: pick<string>("title"),
    data: pick<unknown[]>("data", "rows", "points"),
    xLabel: pick<string>("xLabel", "x_label", "xAxisLabel"),
    yLabel: pick<string>("yLabel", "y_label", "yAxisLabel"),
  };
  if (typeof xRaw === "string") spec.x = xRaw;
  else if (Array.isArray(xRaw)) spec.xValues = xRaw;
  if (typeof yRaw === "string") spec.y = yRaw;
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
      // cai para YAML
    }
  }
  return normalizeSpec(parseSimpleYaml(code));
}

export function specPoints(spec: ChartSpec): DataPoint[] {
  return spec.xValues && spec.yValues
    ? pairParallel(spec.xValues, spec.yValues)
    : coerceDataPoints(spec.data, spec.x, spec.y);
}
