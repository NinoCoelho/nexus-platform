// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Variables a step can reference: the trigger's event fields and the outputs of the steps
// that run before it. Mirrors what the engine puts in the template environment.

export interface Variable { token: string; label: string; group: "trigger" | "step"; stage?: string; hint?: string }

interface StageLike { id: string; type: string; run_after?: string[]; choose?: string[]; pin?: unknown; [k: string]: unknown }
interface TriggerDef { event_shape: Record<string, string> }

const EVENT_TYPES = new Set(["kanban", "vault", "flow", "hook", "satellite", "m365", "google"]);
const TOP_LEVEL: Record<string, string[]> = { manual: ["input"], api: ["input"], webhook: ["body"] };

const OUTPUTS: Record<string, string[]> = {
  tool: ["result"], mcp_tool: ["result"], agent: ["text"], subflow: ["run_id", "outputs"], python: ["result", "stdout"], wait: ["waited_s"],
};

export function triggerVariables(triggers: { type: string }[], catalog: Record<string, TriggerDef>): Variable[] {
  const seen = new Set<string>();
  const out: Variable[] = [];
  for (const t of triggers) {
    const shape = catalog[t.type]?.event_shape ?? {};
    for (const key of Object.keys(shape)) {
      const path = EVENT_TYPES.has(t.type) ? `trigger.event.${key}` : TOP_LEVEL[t.type]?.includes(key) ? `trigger.${key}` : null;
      if (!path || seen.has(path)) continue;
      seen.add(path);
      out.push({ token: "${" + path + "}", label: path.replace(/^trigger\./, ""), group: "trigger", hint: shape[key] });
    }
  }
  return out;
}

/** Stages that finish before `stageId` (transitive run_after), in definition order. */
export function upstreamOf(stages: StageLike[], stageId: string): StageLike[] {
  const byId = new Map(stages.map((s) => [s.id, s]));
  const seen = new Set<string>();
  const walk = (id: string) => {
    for (const d of byId.get(id)?.run_after ?? []) if (!seen.has(d) && byId.has(d)) { seen.add(d); walk(d); }
  };
  walk(stageId);
  return stages.filter((s) => seen.has(s.id));
}

export function stageVariables(
  stages: StageLike[],
  stageId: string,
  lastRun: Record<string, unknown> = {}, // stage id -> its real output from the latest run, if any
): Variable[] {
  const out: Variable[] = [];
  for (const s of upstreamOf(stages, stageId)) {
    const keys = new Set(OUTPUTS[s.type] ?? []);
    if (s.type === "agent" && s.choose?.length) keys.add("choice");
    const real = lastRun[s.id];
    if (real && typeof real === "object") for (const k of Object.keys(real as object)) keys.add(k);
    for (const k of keys) {
      out.push({ token: "${payload.outputs." + s.id + "." + k + "}", label: `${s.id}.${k}`, group: "step", stage: s.id });
    }
  }
  return out;
}

/** What a step of an error branch can read about the failure. */
export const errorVariables = (): Variable[] =>
  ["stage", "code", "message"].map((k) => ({ token: "${payload.error." + k + "}", label: `error.${k}`, group: "step" as const, stage: "error" }));

/** Insert text at the caret of an input/textarea value, returning the new value and caret. */
export function insertAt(value: string, token: string, start: number, end: number): { value: string; caret: number } {
  const s = Math.max(0, Math.min(start, value.length)), e = Math.max(s, Math.min(end, value.length));
  return { value: value.slice(0, s) + token + value.slice(e), caret: s + token.length };
}

// ---- data mapping: real/pinned/schematic data of every source a step can read -------------------

export type PathType = "string" | "number" | "boolean" | "null" | "array" | "object" | "unknown";
export interface PathNode { path: string; type: PathType; sample: unknown; leaf: boolean; depth: number; opaque?: boolean }
export type Origin = "run" | "pin" | "schema";
export interface DataSource { id: string; label: string; origin: Origin; sample: unknown; paths: PathNode[]; prefix: string }

const IDENT = /^[A-Za-z][A-Za-z0-9_]*$/;
const PY_KEYWORDS = new Set(["and", "or", "not", "in", "is", "if", "else", "for", "from", "class", "def", "lambda", "import", "as", "with", "while", "pass", "return", "try", "except", "del", "global", "yield", "async", "await", "assert", "break", "continue", "raise", "finally", "elif", "nonlocal"]);
const MAX_ITEMS = 5; // array elements listed per array (the sample may be huge)

/** Engine syntax: `.key` when the key is a safe identifier (not a Python keyword / name the evaluator
 *  treats as a constant), `['key']` otherwise; array positions are `[0]`. */
export function joinPath(prefix: string, key: string | number): string {
  if (typeof key === "number") return `${prefix}[${key}]`;
  if (IDENT.test(key) && !PY_KEYWORDS.has(key) && !["true", "false", "null"].includes(key)) return prefix ? `${prefix}.${key}` : key;
  return `${prefix}['${key.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}']`;
}
export const tokenOf = (path: string) => "${" + path + "}";
/** `a['b']` -> `a.b`, so hand-typed and generated spellings of one path compare equal. */
export const normPath = (p: string) => p.replace(/\[\s*(['"])(.*?)\1\s*\]/g, ".$2").replace(/\s+/g, "");

function typeOf(v: unknown): PathType {
  return v === null || v === undefined ? "null" : Array.isArray(v) ? "array" : typeof v === "object" ? "object"
    : typeof v === "string" ? "string" : typeof v === "number" ? "number" : typeof v === "boolean" ? "boolean" : "unknown";
}

/** Every addressable path inside `value` (objects, arrays by index, leaves), `maxDepth` levels below the root. */
export function flattenPaths(value: unknown, prefix = "", maxDepth = 4): PathNode[] {
  const out: PathNode[] = [];
  const walk = (v: unknown, path: string, depth: number) => {
    const type = typeOf(v);
    const container = type === "object" || type === "array";
    const entries: [string | number, unknown][] = type === "array" ? (v as unknown[]).slice(0, MAX_ITEMS).map((x, i) => [i, x])
      : type === "object" ? Object.entries(v as Record<string, unknown>) : [];
    const cut = container && depth >= maxDepth && entries.length > 0;
    if (path) out.push({ path, type, sample: v, leaf: !container || entries.length === 0 || cut, depth, ...(cut ? { opaque: true } : {}) });
    if (!container || cut) return;
    for (const [k, x] of entries) walk(x, joinPath(path, k), depth + 1);
  };
  walk(value, prefix, 0);
  return out;
}

export interface DataSourceArgs {
  stages: StageLike[];
  triggers: { type: string }[];
  stageId: string;
  run?: { trigger?: Record<string, unknown>; stages?: Record<string, { output?: unknown }> } | null;
  /** Pinned outputs by stage id; defaults to each stage's own `pin`. */
  pins?: Record<string, unknown>;
  triggerCatalog?: Record<string, TriggerDef & { sample?: Record<string, unknown> }>;
}

export function stagePrefix(id: string): string { return joinPath("payload.outputs", id); }

function schemaNodes(prefix: string, keys: Record<string, string>): PathNode[] {
  return Object.entries(keys).map(([k, hint]) => {
    const type = (["string", "number", "boolean", "array", "object"].includes(hint) ? hint : "unknown") as PathType;
    return { path: joinPath(prefix, k), type, sample: undefined, leaf: true, depth: 1, opaque: true };
  });
}

function triggerSchema(triggers: { type: string }[], catalog: DataSourceArgs["triggerCatalog"] = {}): PathNode[] {
  const nodes: PathNode[] = [];
  const seen = new Set<string>();
  const add = (list: PathNode[]) => list.forEach((n) => { if (!seen.has(n.path)) { seen.add(n.path); nodes.push(n); } });
  for (const t of triggers) {
    const shape = catalog[t.type]?.event_shape ?? {};
    if (EVENT_TYPES.has(t.type)) add(schemaNodes("trigger.event", shape));
    else for (const k of TOP_LEVEL[t.type] ?? []) if (k in shape) add(schemaNodes("trigger", { [k]: shape[k] }));
  }
  return nodes;
}

/** Trigger first, then the steps upstream of `stageId`. Sample preference: last run > pin > schema. */
export function dataSources({ stages, triggers, stageId, run, pins, triggerCatalog }: DataSourceArgs): DataSource[] {
  const out: DataSource[] = [];
  const rt = run?.trigger;
  if (rt && typeof rt === "object") {
    const { type: _t, ...rest } = rt as Record<string, unknown>; // eslint-disable-line @typescript-eslint/no-unused-vars
    const shown = Object.fromEntries(Object.entries(rest).filter(([, v]) => v !== null && v !== undefined));
    out.push({ id: "trigger", label: "trigger", origin: "run", sample: shown, prefix: "trigger", paths: flattenPaths(shown, "trigger") });
  } else {
    const paths = triggerSchema(triggers, triggerCatalog);
    if (paths.length) out.push({ id: "trigger", label: "trigger", origin: "schema", sample: undefined, prefix: "trigger", paths });
  }
  for (const s of upstreamOf(stages, stageId)) {
    const prefix = stagePrefix(s.id);
    const real = run?.stages?.[s.id]?.output;
    const pin = pins ? pins[s.id] : s.pin;
    if (real !== undefined) out.push({ id: s.id, label: s.id, origin: "run", sample: real, prefix, paths: flattenPaths(real, prefix) });
    else if (pin !== undefined && pin !== null) out.push({ id: s.id, label: s.id, origin: "pin", sample: pin, prefix, paths: flattenPaths(pin, prefix) });
    else {
      const keys: Record<string, string> = {};
      for (const k of OUTPUTS[s.type] ?? []) keys[k] = "unknown";
      if (s.type === "agent" && s.choose?.length) keys.choice = "string";
      out.push({ id: s.id, label: s.id, origin: "schema", sample: undefined, prefix, paths: schemaNodes(prefix, keys) });
    }
  }
  return out;
}

/** Lookup used to flag `${...}` references the sources can't resolve. */
export interface PathIndex { known: Set<string>; opaque: string[] }
export function pathIndex(sources: DataSource[]): PathIndex {
  const known = new Set<string>(), opaque: string[] = [];
  for (const s of sources) {
    known.add(normPath(s.prefix));
    for (const n of s.paths) { known.add(normPath(n.path)); if (n.opaque) opaque.push(normPath(n.path)); }
  }
  return { known, opaque };
}
/** true/false = judged; null = not something we can judge (not a trigger/step reference, or inside opaque data). */
export function isKnownPath(expr: string, idx: PathIndex): boolean | null {
  const p = normPath(expr.trim());
  if (!/^(trigger\b|payload\.outputs\.)/.test(p)) return null;
  if (idx.known.has(p)) return true;
  const stripIdx = (x: string) => x.replace(/\[\d+\]/g, "");
  if (idx.opaque.some((o) => p.startsWith(o + ".") || p.startsWith(o + "["))) return null;
  // `trigger` alone / `trigger.event` style roots that exist as prefixes of known paths
  if ([...idx.known].some((k) => k.startsWith(p + ".") || k.startsWith(p + "["))) return true;
  // indexes beyond the sampled window of an array
  const loose = stripIdx(p);
  return [...idx.known].some((k) => stripIdx(k) === loose) ? true : false;
}

// ---- autocomplete helpers --------------------------------------------------------------------

/** If the caret sits inside an unclosed `${`, the text typed after it and where it starts. */
export function activeExpr(value: string, caret: number): { start: number; query: string } | null {
  const before = value.slice(0, caret);
  const i = before.lastIndexOf("${");
  if (i < 0 || before.indexOf("}", i) >= 0) return null;
  return { start: i + 2, query: before.slice(i + 2) };
}
/** Paths matching what was typed: prefix matches first, then substring matches (case-insensitive). */
export function filterPaths(paths: string[], query: string, limit = 8): string[] {
  const q = normPath(query).toLowerCase();
  if (!q) return paths.slice(0, limit);
  const pre: string[] = [], sub: string[] = [];
  for (const p of paths) {
    const n = normPath(p).toLowerCase();
    if (n.startsWith(q)) pre.push(p); else if (n.includes(q)) sub.push(p);
  }
  return [...pre, ...sub].slice(0, limit);
}
/** Replace the half-typed expression with a full one and close the `${`. Returns new value and caret. */
export function completeExpr(value: string, caret: number, path: string): { value: string; caret: number } | null {
  const a = activeExpr(value, caret);
  if (!a) return null;
  const rest = value.slice(caret);
  const tail = rest.startsWith("}") ? "" : "}";
  const next = value.slice(0, a.start) + path + tail + rest;
  return { value: next, caret: a.start + path.length + 1 };
}

export interface ExecState { ok: boolean; reason: "trigger" | "steps" | null; missing: string[] }
interface RunLike { trigger?: unknown; stages: Record<string, { status: string }> }

/** A step can be executed once the run has trigger data and every upstream step is COMPLETED/SKIPPED in it. */
export function executableState(stages: StageLike[], stageId: string, run: RunLike | null | undefined): ExecState {
  if (!run || !run.trigger) return { ok: false, reason: "trigger", missing: [] };
  const missing = upstreamOf(stages, stageId).map((s) => s.id)
    .filter((id) => !["COMPLETED", "SKIPPED"].includes(run.stages[id]?.status ?? ""));
  return missing.length ? { ok: false, reason: "steps", missing } : { ok: true, reason: null, missing: [] };
}
