// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure model of the v2 editor: positions (stored as top-level `layout:` in the YAML, ignored by
// the engine), inserting steps, editing triggers, one-line summaries and undo/redo history.
import { type StageDoc, type WfDoc, ID_RE, layout, nextStageId, removeStage, renameStage, stagesOf } from "../canvasModel.ts";

export type Pos = { x: number; y: number };
export const NODE_W = 232;
export const NODE_H = 76;
const GAP_X = 96;
const GAP_Y = 36;
const clone = <T,>(v: T): T => structuredClone(v);

export const triggerKey = (i: number) => `@trigger:${i}`;
export const triggersOf = (doc: WfDoc | null) => (Array.isArray(doc?.triggers) ? (doc!.triggers as { type: string; [k: string]: unknown }[]) : []);

// ---- positions ----------------------------------------------------------------------------

export function storedLayout(doc: WfDoc | null): Record<string, Pos> {
  const raw = doc?.layout;
  const out: Record<string, Pos> = {};
  if (raw && typeof raw === "object") {
    for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
      const p = v as Partial<Pos> | null;
      if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) out[k] = { x: Math.round(p.x as number), y: Math.round(p.y as number) };
    }
  }
  return out;
}

/** Layered auto-layout; triggers stack in a column to the left of layer 0. */
export function autoPositions(doc: WfDoc | null): Record<string, Pos> {
  const stages = stagesOf(doc);
  const out: Record<string, Pos> = {};
  const lay = layout(stages).pos;
  const rows = new Map<number, number>();
  for (const s of stages) {
    const layer = lay[s.id]?.layer ?? 0;
    const row = rows.get(layer) ?? 0;
    rows.set(layer, row + 1);
    out[s.id] = { x: (layer + 1) * (NODE_W + GAP_X), y: row * (NODE_H + GAP_Y) };
  }
  triggersOf(doc).forEach((_, i) => { out[triggerKey(i)] = { x: 0, y: i * (NODE_H + GAP_Y) }; });
  return out;
}

/** What the canvas draws: the stored position when there is one, otherwise the automatic one. */
export function positions(doc: WfDoc | null): Record<string, Pos> {
  return { ...autoPositions(doc), ...storedLayout(doc) };
}

export function setPos(doc: WfDoc, key: string, pos: Pos): WfDoc {
  const next = clone(doc);
  const lay = (next.layout && typeof next.layout === "object" ? next.layout : {}) as Record<string, Pos>;
  lay[key] = { x: Math.round(pos.x), y: Math.round(pos.y) };
  next.layout = lay;
  return next;
}

/** "Arrange": forget every stored position so the automatic layout applies again. */
export function arrange(doc: WfDoc): WfDoc {
  if (!("layout" in doc)) return doc;
  const next = clone(doc);
  delete next.layout;
  return next;
}

const overlaps = (a: Pos, b: Pos) => Math.abs(a.x - b.x) < NODE_W + 12 && Math.abs(a.y - b.y) < NODE_H + 12;

function freeSpot(doc: WfDoc, want: Pos): Pos {
  const taken = Object.values(positions(doc));
  const p = { ...want };
  for (let i = 0; i < 200 && taken.some((t) => overlaps(t, p)); i++) p.y += NODE_H + GAP_Y;
  return p;
}

// ---- stages -------------------------------------------------------------------------------

function baseId(fields: Record<string, unknown>): string {
  const raw = String(fields.tool || fields.type || "step").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  return /^[a-z]/.test(raw) ? raw.slice(0, 40) : "step";
}

/** Adds a stage built from catalog fields. `after` = runs after that stage; the node is placed to its right. */
export function addStageWith(doc: WfDoc, fields: Record<string, unknown>, after?: string): { doc: WfDoc; id: string } {
  const next = clone(doc);
  const stages = stagesOf(next).slice();
  const id = nextStageId(stages, baseId(fields));
  const stage: StageDoc = { id, ...(clone(fields) as Record<string, unknown>), type: String(fields.type) };
  if (after && stages.some((s) => s.id === after)) stage.run_after = [after];
  const anchor = after ? positions(doc)[after] : undefined;
  stages.push(stage);
  next.stages = stages;
  const spot = freeSpot(doc, anchor ? { x: anchor.x + NODE_W + GAP_X, y: anchor.y } : { x: (stages.length > 1 ? 1 : 1) * (NODE_W + GAP_X), y: 0 });
  return { doc: setPos(next, id, spot), id };
}

/** Insert in the middle of an edge: from -> new -> to. */
export function insertBetween(doc: WfDoc, from: string, to: string, fields: Record<string, unknown>): { doc: WfDoc; id: string } {
  const r = addStageWith(doc, fields, from);
  const next = clone(r.doc);
  const t = stagesOf(next).find((s) => s.id === to);
  if (t) t.run_after = (t.run_after ?? []).map((d) => (d === from ? r.id : d));
  return { doc: next, id: r.id };
}

/** Insert between a trigger and the stages that start the flow: new stage becomes the first one. */
export function insertAtStart(doc: WfDoc, fields: Record<string, unknown>): { doc: WfDoc; id: string } {
  const r = addStageWith(doc, fields);
  const next = clone(r.doc);
  const roots = stagesOf(next).filter((s) => s.id !== r.id && s.on_error === undefined && !(s.run_after && s.run_after.length));
  for (const s of roots) s.run_after = [r.id];
  return { doc: next, id: r.id };
}

export function removeStageClean(doc: WfDoc, id: string): WfDoc {
  const next = removeStage(doc, id);
  if (next.layout && typeof next.layout === "object") {
    const lay = { ...(next.layout as Record<string, Pos>) };
    delete lay[id];
    next.layout = lay;
  }
  return next;
}

export function renameStageClean(doc: WfDoc, from: string, to: string): WfDoc | null {
  if (!ID_RE.test(to)) return null;
  const next = renameStage(doc, from, to);
  if (!next || next === doc) return next;
  const lay = next.layout as Record<string, Pos> | undefined;
  if (lay && from in lay) { lay[to] = lay[from]; delete lay[from]; }
  return next;
}

// ---- triggers -----------------------------------------------------------------------------

export const TRIGGER_DEFAULTS: Record<string, Record<string, unknown>> = {
  manual: {}, api: {}, webhook: {}, cron: { schedule: "0 9 * * *" }, kanban: { event: "moved" },
  vault: { path: "inbox/*.md" }, flow: { workflow: "", on: "any" }, hook: { hook: "" }, satellite: { sensor: "", state: "fired" }, m365: { event: "mail.received" }, google: { event: "mail.received" },
};

export function addTrigger(doc: WfDoc, type: string): WfDoc {
  const next = clone(doc);
  next.triggers = [...triggersOf(next), { type, ...clone(TRIGGER_DEFAULTS[type] ?? {}) }];
  return next;
}

export function setTrigger(doc: WfDoc, i: number, trig: { type: string; [k: string]: unknown }): WfDoc {
  const next = clone(doc);
  const list = triggersOf(next).slice();
  if (!list[i]) return doc;
  // empty values never reach the YAML
  list[i] = Object.fromEntries(Object.entries(trig).filter(([, v]) => v !== undefined && v !== "")) as typeof trig;
  next.triggers = list;
  return next;
}

export function removeTrigger(doc: WfDoc, i: number): WfDoc {
  const next = clone(doc);
  next.triggers = triggersOf(next).filter((_, j) => j !== i);
  if (next.layout && typeof next.layout === "object") {
    const old = next.layout as Record<string, Pos>;
    const lay: Record<string, Pos> = {};
    for (const [k, v] of Object.entries(old)) {
      const m = /^@trigger:(\d+)$/.exec(k);
      if (!m) lay[k] = v;
      else if (Number(m[1]) < i) lay[k] = v;
      else if (Number(m[1]) > i) lay[triggerKey(Number(m[1]) - 1)] = v;
    }
    next.layout = lay;
  }
  return next;
}

// ---- summaries ----------------------------------------------------------------------------

const cut = (s: string, n = 60) => { const t = s.replace(/\s+/g, " ").trim(); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };

export function stageSummary(s: StageDoc): string {
  switch (s.type) {
    case "tool": {
      const args = (s.args ?? {}) as Record<string, unknown>;
      const first = Object.entries(args).find(([, v]) => typeof v === "string" && v);
      return cut(first ? `${first[1]}` : String(s.tool ?? ""));
    }
    case "mcp_tool": return cut(`${s.server ?? ""} · ${s.tool ?? ""}`);
    case "agent": return cut(String(s.goal ?? ""));
    case "gate": return cut(String(s.prompt ?? ""));
    case "wait": return s.seconds ? `${s.seconds}s` : "";
    case "subflow": return String(s.workflow ?? "");
    case "python": return cut(String(s.file ?? s.code ?? "").trim().split("\n")[0]);
    default: return "";
  }
}

export function triggerSummary(t: { type: string; [k: string]: unknown }): string {
  const v = (k: string) => (t[k] === undefined ? "" : String(t[k]));
  switch (t.type) {
    case "cron": return v("schedule");
    case "kanban": return [v("board").split("/").pop(), v("lane"), v("event")].filter(Boolean).join(" · ");
    case "vault": return v("path");
    case "flow": return [v("workflow"), v("on")].filter(Boolean).join(" · ");
    case "hook": return v("hook");
    case "satellite": return [v("sensor"), v("device"), v("state")].filter(Boolean).join(" · ");
    case "m365":
    case "google": // same events and filters
      if (t.event === "calendar.upcoming") return [v("event"), `${t.minutes_before ?? 10} min`].join(" · ");
      if (t.event === "teams.message") return [v("event"), v("chat_id") || [v("team_id"), v("channel_id")].filter(Boolean).join("/"), v("from") && `from ${v("from")}`].filter(Boolean).join(" · ");
      if (t.event === "file.changed") return [v("event"), v("kind"), v("folder") || v("drive_id"), v("name")].filter(Boolean).join(" · ");
      if (t.event === "mail.sent") return [v("event"), v("mailbox"), v("to") && `to ${v("to")}`, v("subject") && `subject ${v("subject")}`].filter(Boolean).join(" · ");
      return [v("event"), v("mailbox"), v("from") && `from ${v("from")}`, v("subject") && `subject ${v("subject")}`, v("importance")].filter(Boolean).join(" · ");
    default: return "";
  }
}

// ---- history (undo/redo) ------------------------------------------------------------------

export interface History<T> { past: T[]; present: T; future: T[] }
export const hNew = <T,>(present: T): History<T> => ({ past: [], present, future: [] });
export function hPush<T>(h: History<T>, next: T, limit = 100): History<T> {
  if (next === h.present) return h;
  return { past: [...h.past, h.present].slice(-limit), present: next, future: [] };
}
export const hUndo = <T,>(h: History<T>): History<T> =>
  h.past.length ? { past: h.past.slice(0, -1), present: h.past[h.past.length - 1], future: [h.present, ...h.future] } : h;
export const hRedo = <T,>(h: History<T>): History<T> =>
  h.future.length ? { past: [...h.past, h.present], present: h.future[0], future: h.future.slice(1) } : h;

/** Deletes a workflow. An unsaved draft has nothing on the server; "not found" means already gone. */
export async function deleteWorkflow(saved: boolean, remove: () => Promise<unknown>, gone: (e: unknown) => boolean): Promise<void> {
  if (!saved) return;
  try { await remove(); }
  catch (e) { if (!gone(e)) throw e; }
}
