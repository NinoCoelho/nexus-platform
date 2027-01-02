// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure workflow canvas logic (no React): the YAML is the source of truth, the canvas edits its
// JSON document. Positions are NOT saved (automatic layered layout), so the vault
// file gets no UI metadata.

export type Json = unknown;
export interface StageDoc {
  id: string;
  type: string;
  run_after?: string[];
  run_if?: string;
  /** Error handler: the stages it covers, or "*" for the whole workflow. */
  on_error?: string[] | "*";
  handled?: boolean;
  retry?: { max_attempts?: number; backoff_s?: number };
  [key: string]: Json;
}
export interface WfDoc {
  stages?: StageDoc[];
  triggers?: { type: string; [k: string]: Json }[];
  [key: string]: Json;
}

export const STAGE_TYPES = ["tool", "agent", "gate", "branch", "wait", "subflow", "mcp_tool", "python"] as const;
export const ID_RE = /^[a-z][a-z0-9_-]{0,63}$/;

export type FieldKind = "text" | "textarea" | "json" | "list" | "number";
export interface FieldSpec { key: string; kind: FieldKind; required?: boolean }

/** Known fields per stage type (the remaining YAML fields are preserved intact). */
export const FIELDS: Record<string, FieldSpec[]> = {
  tool: [{ key: "tool", kind: "text", required: true }, { key: "args", kind: "json" }],
  mcp_tool: [{ key: "server", kind: "text", required: true }, { key: "tool", kind: "text", required: true }, { key: "args", kind: "json" }],
  agent: [{ key: "goal", kind: "textarea", required: true }, { key: "choose", kind: "list" }, { key: "default", kind: "text" }, { key: "fail_prefix", kind: "text" }],
  gate: [{ key: "prompt", kind: "textarea" }, { key: "schema", kind: "json" }],
  wait: [{ key: "seconds", kind: "number" }],
  subflow: [{ key: "workflow", kind: "text", required: true }, { key: "input", kind: "json" }],
  branch: [],
  python: [{ key: "code", kind: "textarea" }, { key: "file", kind: "text" }, { key: "input", kind: "json" }, { key: "timeout_seconds", kind: "number" }],
};

const DEFAULTS: Record<string, Record<string, Json>> = {
  tool: { tool: "http_call", args: {} },
  mcp_tool: { server: "", tool: "", args: {} },
  agent: { goal: "Describe what the agent should do" },
  gate: { prompt: "Approve?" },
  wait: { seconds: 60 },
  subflow: { workflow: "", input: {} },
  branch: {},
  python: { code: "result = inputs", input: {} },
};

export const stagesOf = (doc: WfDoc | null): StageDoc[] => (Array.isArray(doc?.stages) ? (doc!.stages as StageDoc[]) : []);
const clone = <T,>(v: T): T => structuredClone(v);
/** What a stage comes after: `run_after`, or for a handler the stages it names. */
const parents = (s: StageDoc): string[] => [...(s.run_after ?? []), ...(Array.isArray(s.on_error) ? s.on_error : [])];

// --- layout --------------------------------------------------------------------------------

export const NODE_W = 172;
export const NODE_H = 56;
const GAP_X = 72;
const GAP_Y = 28;
const PAD = 16;

export interface Layout {
  pos: Record<string, { x: number; y: number; layer: number }>;
  width: number;
  height: number;
}

/** Layer = longest path to the stage (unknown references and cycles do not break the layout). */
export function layout(stages: StageDoc[]): Layout {
  const byId = new Map(stages.map((s) => [s.id, s]));
  const memo = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (id: string): number => {
    const known = memo.get(id);
    if (known !== undefined) return known;
    if (visiting.has(id)) return 0; // cycle: the validator reports it, here we just do not hang
    visiting.add(id);
    const node = byId.get(id);
    const deps = (node ? parents(node) : []).filter((d) => byId.has(d) && d !== id);
    const d = deps.length ? 1 + Math.max(...deps.map(depth)) : 0;
    visiting.delete(id);
    memo.set(id, d);
    return d;
  };
  const rows = new Map<number, number>();
  const pos: Layout["pos"] = {};
  let maxLayer = 0;
  let maxRow = 0;
  for (const s of stages) {
    const layer = depth(s.id);
    const row = rows.get(layer) ?? 0;
    rows.set(layer, row + 1);
    pos[s.id] = { x: PAD + layer * (NODE_W + GAP_X), y: PAD + row * (NODE_H + GAP_Y), layer };
    maxLayer = Math.max(maxLayer, layer);
    maxRow = Math.max(maxRow, row);
  }
  return {
    pos,
    width: PAD * 2 + (maxLayer + 1) * NODE_W + maxLayer * GAP_X,
    height: PAD * 2 + (maxRow + 1) * NODE_H + maxRow * GAP_Y,
  };
}

// --- editing ---------------------------------------------------------------------------------

export function nextStageId(stages: StageDoc[], type: string): string {
  const used = new Set(stages.map((s) => s.id));
  for (let n = 1; ; n++) {
    const id = `${type.replace(/[^a-z0-9]/g, "_")}${n}`;
    if (!used.has(id)) return id;
  }
}

/** New stage; with `after`, it goes after that one (run_after). Returns the new document and the created id. */
export function addStage(doc: WfDoc, type: string, after?: string): { doc: WfDoc; id: string } {
  const next = clone(doc);
  const stages = stagesOf(next).slice();
  const id = nextStageId(stages, type);
  const stage: StageDoc = { id, type, ...clone(DEFAULTS[type] ?? {}) };
  if (after && stages.some((s) => s.id === after)) stage.run_after = [after];
  stages.push(stage);
  next.stages = stages;
  return { doc: next, id };
}

export function removeStage(doc: WfDoc, id: string): WfDoc {
  const next = clone(doc);
  next.stages = stagesOf(next)
    .filter((s) => s.id !== id)
    .map((x) => { // the list may end up empty: the validator reports it, so a handler never turns into a first step
      const s = Array.isArray(x.on_error) && x.on_error.includes(id) ? { ...x, on_error: x.on_error.filter((d) => d !== id) } : x;
      if (!s.run_after?.includes(id)) return s;
      const rest = s.run_after.filter((d) => d !== id);
      const { run_after: _drop, ...others } = s;
      return rest.length ? { ...others, run_after: rest } : (others as StageDoc);
    });
  return next;
}

/** Quem depende (direta ou indiretamente) de `id`. */
function downstream(stages: StageDoc[], id: string): Set<string> {
  const out = new Set<string>();
  const walk = (cur: string) => {
    for (const s of stages) if (parents(s).includes(cur) && !out.has(s.id)) { out.add(s.id); walk(s.id); }
  };
  walk(id);
  return out;
}

/** `to` passar a rodar depois de `from` cria ciclo? */
export function wouldCycle(stages: StageDoc[], from: string, to: string): boolean {
  return from === to || downstream(stages, to).has(from);
}

/** Liga/desliga "to roda depois de from". Devolve null se criaria um ciclo. */
export function toggleDep(doc: WfDoc, from: string, to: string): WfDoc | null {
  const stages = stagesOf(doc);
  const target = stages.find((s) => s.id === to);
  if (!target || !stages.some((s) => s.id === from)) return null;
  const has = target.run_after?.includes(from) ?? false;
  if (!has && wouldCycle(stages, from, to)) return null;
  const next = clone(doc);
  const t = stagesOf(next).find((s) => s.id === to)!;
  const list = has ? (t.run_after ?? []).filter((d) => d !== from) : [...(t.run_after ?? []), from];
  if (list.length) t.run_after = list; else delete t.run_after;
  return next;
}

export type Link = { from: string; to: string; error?: boolean };

/** Removes "to runs after from" (no-op when that dependency is not there). */
export function removeDep(doc: WfDoc, from: string, to: string): WfDoc {
  const has = stagesOf(doc).find((s) => s.id === to)?.run_after?.includes(from);
  return has ? toggleDep(doc, from, to) ?? doc : doc;
}

/** Moves a connection to new ends, atomically. null = the new link would create a cycle; a link
 *  that already exists (or ends that are not stages) leaves the document untouched. */
export function moveDep(doc: WfDoc, old: Link, next: Link): WfDoc | null {
  const stages = stagesOf(doc);
  const known = (id: string) => stages.some((s) => s.id === id);
  if ((old.from === next.from && old.to === next.to) || !known(next.from) || !known(next.to)) return doc;
  if (stages.find((s) => s.id === next.to)!.run_after?.includes(next.from)) return doc;
  return toggleDep(removeDep(doc, old.from, old.to), next.from, next.to);
}

// --- error handlers --------------------------------------------------------------------------

/** Stages that only run after a failure: handlers and whatever runs after them. */
export function errorBranch(stages: StageDoc[]): Set<string> {
  const out = new Set(stages.filter((s) => s.on_error !== undefined).map((s) => s.id));
  for (let size = -1; size !== out.size;) {
    size = out.size;
    for (const s of stages) if (s.run_after?.some((d) => out.has(d))) out.add(s.id);
  }
  return out;
}

/** Steps that stop being error-only: after the change they run in the normal flow. */
export function releasedSteps(before: StageDoc[], after: StageDoc[]): string[] {
  const was = errorBranch(before), is = errorBranch(after);
  return after.filter((s) => was.has(s.id) && !is.has(s.id)).map((s) => s.id);
}

export type LinkError = "cycle" | "deps" | "branch" | "taken" | "gate" | "catchAll";

/** "When `covered` fails, run `handler`". Returns the new document or why it cannot be done. */
export function linkError(doc: WfDoc, covered: string, handler: string): WfDoc | LinkError {
  const stages = stagesOf(doc);
  const target = stages.find((s) => s.id === handler);
  if (!target || !stages.some((s) => s.id === covered) || covered === handler) return "cycle";
  if (Array.isArray(target.on_error) && target.on_error.includes(covered)) return doc;
  if (target.on_error === "*") return "catchAll";
  if (target.run_after?.length) return "deps";
  if (errorBranch(stages).has(covered)) return "branch";
  if (stages.some((s) => Array.isArray(s.on_error) && s.on_error.includes(covered))) return "taken";
  if (wouldCycle(stages, covered, handler)) return "cycle";
  const next = clone(doc);
  const t = stagesOf(next).find((s) => s.id === handler)!;
  t.on_error = [...(Array.isArray(t.on_error) ? t.on_error : []), covered];
  const branch = errorBranch(stagesOf(next));
  if (branch.has(covered)) return "branch";
  if (stagesOf(next).some((s) => s.type === "gate" && branch.has(s.id))) return "gate";
  return next;
}

export function unlinkError(doc: WfDoc, covered: string, handler: string): WfDoc {
  const t = stagesOf(doc).find((s) => s.id === handler);
  if (!Array.isArray(t?.on_error) || !t.on_error.includes(covered)) return doc;
  return setRaw(doc, handler, "on_error", t.on_error.filter((d) => d !== covered));
}

/** Moves an error line to other ends, atomically. */
export function moveError(doc: WfDoc, old: Link, next: Link): WfDoc | LinkError {
  if (old.from === next.from && old.to === next.to) return doc;
  return linkError(unlinkError(doc, old.from, old.to), next.from, next.to);
}

/** Like setStageField but keeps an empty list (a handler with nothing to cover stays a handler). */
function setRaw(doc: WfDoc, id: string, key: string, value: Json): WfDoc {
  const next = clone(doc);
  const s = stagesOf(next).find((x) => x.id === id);
  if (s) s[key] = value;
  return next;
}

/** Turns a stage into a handler ([] or "*") or back into an ordinary one (undefined). */
export function setHandler(doc: WfDoc, id: string, on: string[] | "*" | undefined): WfDoc {
  if (on !== undefined) return setRaw(doc, id, "on_error", on);
  return setStageField(setStageField(doc, id, "on_error", undefined), id, "handled", undefined);
}

const rewriteRefs = (v: Json, from: string, to: string): Json => {
  if (typeof v === "string") {
    return v.replace(new RegExp(`\\boutputs\\.${from.replace(/[-]/g, "\\-")}(?![a-z0-9_-])`, "g"), `outputs.${to}`);
  }
  if (Array.isArray(v)) return v.map((x) => rewriteRefs(x, from, to));
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, rewriteRefs(x, from, to)]));
  return v;
};

/** Renames and updates `run_after` and the `outputs.<id>` references in run_if/args/goal/prompt. */
export function renameStage(doc: WfDoc, from: string, to: string): WfDoc | null {
  const stages = stagesOf(doc);
  if (!ID_RE.test(to) || (to !== from && stages.some((s) => s.id === to)) || !stages.some((s) => s.id === from)) return null;
  if (to === from) return doc;
  const next = clone(doc);
  next.stages = stagesOf(next).map((s) => {
    const r = rewriteRefs(s, from, to) as StageDoc;
    if (r.id === from) r.id = to;
    if (r.run_after) r.run_after = r.run_after.map((d) => (d === from ? to : d));
    if (Array.isArray(r.on_error)) r.on_error = r.on_error.map((d) => (d === from ? to : d));
    return r;
  });
  return next;
}

/** Writes a stage field; empty removes the key (so the YAML does not fill up with `x: ""`). */
export function setStageField(doc: WfDoc, id: string, key: string, value: Json): WfDoc {
  const next = clone(doc);
  const s = stagesOf(next).find((x) => x.id === id);
  if (!s) return doc;
  const empty = value === undefined || value === "" || (Array.isArray(value) && value.length === 0);
  if (empty) delete s[key]; else s[key] = value;
  return next;
}

export function setStageType(doc: WfDoc, id: string, type: string): WfDoc {
  const next = clone(doc);
  const s = stagesOf(next).find((x) => x.id === id);
  if (!s || s.type === type) return doc;
  // type change: what was specific to the old type goes away and the new type's defaults come in
  for (const f of FIELDS[s.type] ?? []) delete s[f.key];
  s.type = type;
  for (const [k, v] of Object.entries(clone(DEFAULTS[type] ?? {}))) if (!(k in s)) s[k] = v;
  return next;
}

/** `retry` only exists in the YAML if some value was set. */
export function setRetry(doc: WfDoc, id: string, attempts: number | undefined, backoff: number | undefined): WfDoc {
  const retry: Record<string, number> = {};
  if (attempts && attempts > 1) retry.max_attempts = attempts;
  if (backoff && backoff > 0) retry.backoff_s = backoff;
  return setStageField(doc, id, "retry", Object.keys(retry).length ? retry : undefined);
}
