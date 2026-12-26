// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure helpers over the connector/trigger catalogs: which connector owns a stage, which steps
// change data when a test really runs, and the sample payload for "Test workflow".
import type { CatalogAction, Connector, TriggerDef } from "../api";
import type { StageDoc, WfDoc } from "../canvasModel.ts";
import { stagesOf } from "../canvasModel.ts";
import { triggersOf } from "./editorModel.ts";

/** Event triggers deliver `trigger.event`; manual/api/webhook/cron carry `input`/`body` at top level. */
export const EVENT_TRIGGERS = ["kanban", "vault", "flow", "hook", "satellite", "m365", "google"];

export function actionOf(catalog: Connector[], s: StageDoc): { connector: Connector; action: CatalogAction } | undefined {
  for (const connector of catalog) {
    for (const action of connector.actions) {
      const b = action.binding;
      const hit = b.type === s.type && (b.type === "tool" ? b.tool === s.tool : b.type === "mcp_tool" ? b.server === s.server && b.tool === s.tool : true);
      if (hit) return { connector, action };
    }
  }
  return undefined;
}

/** Connector that owns a stage, for its icon/label. Native stages map by type; tools by name; MCP by server+tool. */
export function connectorOf(catalog: Connector[], s: StageDoc): { connector?: Connector; label: string } {
  const hit = actionOf(catalog, s);
  if (!hit) return { label: String(s.type) };
  const b = hit.action.binding;
  return { connector: hit.connector, label: b.type === "tool" || b.type === "mcp_tool" ? hit.action.label : hit.connector.name };
}

/**
 * Steps that can change something outside the workflow when a test really runs.
 * Control-flow nodes (gate, wait, branch) are harmless; an agent or subflow can do anything,
 * and a tool/MCP action unknown to the catalog is treated as mutating (fail on the safe side).
 */
export function mutatingSteps(doc: WfDoc, catalog: Connector[]): { id: string; label: string }[] {
  const out: { id: string; label: string }[] = [];
  for (const s of stagesOf(doc)) {
    if (["gate", "wait", "branch"].includes(s.type)) continue;
    const hit = actionOf(catalog, s);
    if (hit && !hit.action.mutating) continue;
    out.push({ id: s.id, label: connectorOf(catalog, s).label });
  }
  return out;
}

export interface Payload { trigger: string; kind: "event" | "input" | "body"; sample: Record<string, unknown> }

/** One sample per trigger of the workflow (first event trigger first), from the trigger catalog. */
export function payloadsFor(doc: WfDoc, triggerCatalog: Record<string, TriggerDef>): Payload[] {
  const list: Payload[] = [];
  for (const t of triggersOf(doc)) {
    const def = triggerCatalog[t.type];
    if (!def || list.some((p) => p.trigger === t.type)) continue;
    const kind = EVENT_TRIGGERS.includes(t.type) ? "event" : t.type === "webhook" ? "body" : "input";
    // a kanban/vault/... sample is shaped like the event; manual/api carry `input`, webhook `body`
    const sample = kind === "event" ? def.sample : (def.sample[kind] as Record<string, unknown> | undefined) ?? {};
    list.push({ trigger: t.type, kind, sample: { ...sample } });
  }
  if (!list.length) list.push({ trigger: "manual", kind: "input", sample: {} });
  const rank = (k: string) => (k === "event" ? 0 : k === "body" ? 1 : 2);
  return list.sort((a, b) => rank(a.kind) - rank(b.kind));
}

export function parsePayload(text: string): { ok: true; value: Record<string, unknown> } | { ok: false } {
  if (!text.trim()) return { ok: true, value: {} };
  try {
    const v = JSON.parse(text);
    return v && typeof v === "object" && !Array.isArray(v) ? { ok: true, value: v as Record<string, unknown> } : { ok: false };
  } catch { return { ok: false }; }
}

/** Compact one-line summary of a run's stages for the history list. */
export function runCounts(stages: Record<string, { status: string }> | undefined): Record<string, number> {
  const c: Record<string, number> = {};
  for (const s of Object.values(stages ?? {})) c[s.status] = (c[s.status] ?? 0) + 1;
  return c;
}
