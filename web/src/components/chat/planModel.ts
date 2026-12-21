// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { Msg } from "./chatUtils";

// Result of the `plan` tool: parsing and progress (pure functions).

export type PlanStepStatus = "open" | "done" | "skipped" | "failed";
export type PlanStep = { id: string; text: string; status: PlanStepStatus; note?: string };
export type PlanPhase = { name: string; gate: "auto" | "user"; exit_check?: string; steps: PlanStep[] };
export type PlanData = {
  title: string;
  status: string;
  current_phase: number;
  phases: PlanPhase[];
  log: string[];
};
export type PlanResult = { path: string; plan: PlanData };

/** Planos antigos guardaram o passo como repr Python `{'id': '2.1', 'text': '...'}`. */
export function cleanStepText(raw: string): string {
  const t = raw.trim();
  if (!t.startsWith("{") || !t.endsWith("}")) return raw;
  try {
    const d = JSON.parse(t);
    if (d && typeof d.text === "string") return d.text;
  } catch { /* not JSON: try Python repr */ }
  const m = t.match(/'text':\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")\s*[,}]/);
  const v = m?.[1] ?? m?.[2];
  return v !== undefined ? v.replace(/\\(['"\\])/g, "$1") : raw;
}

const STEP_STATUSES = ["open", "done", "skipped", "failed"];

/** Parses the JSON returned by the tool; null if it is not a valid plan. */
export function parsePlanResult(raw: unknown): PlanResult | null {
  let v: unknown = raw;
  if (typeof raw === "string") {
    try { v = JSON.parse(raw); } catch { return null; }
  }
  const o = v as { ok?: unknown; path?: unknown; plan?: Record<string, unknown> | null } | null;
  if (!o || typeof o !== "object" || o.ok !== true || !o.plan || typeof o.plan !== "object") return null;
  const p = o.plan;
  if (typeof p.title !== "string" || typeof p.status !== "string" || !Array.isArray(p.phases)) return null;
  const phases: PlanPhase[] = (p.phases as Record<string, unknown>[]).map((ph) => ({
    name: String(ph?.name ?? ""),
    gate: ph?.gate === "auto" ? "auto" : "user",
    exit_check: typeof ph?.exit_check === "string" ? ph.exit_check : "",
    steps: (Array.isArray(ph?.steps) ? (ph.steps as Record<string, unknown>[]) : []).map((s) => ({
      id: String(s?.id ?? ""),
      text: cleanStepText(String(s?.text ?? "")),
      status: (STEP_STATUSES.includes(s?.status as string) ? s.status : "open") as PlanStepStatus,
      ...(typeof s?.note === "string" && s.note ? { note: s.note } : {}),
    })),
  }));
  return {
    path: typeof o.path === "string" ? o.path : "",
    plan: {
      title: p.title,
      status: p.status,
      current_phase: Number(p.current_phase) || 1,
      phases,
      log: Array.isArray(p.log) ? (p.log as unknown[]).map(String) : [],
    },
  };
}

/** Latest valid `plan` result among the steps (chronological order). */
export function latestPlan(steps: { name: string; result?: string }[]): PlanResult | null {
  for (let i = steps.length - 1; i >= 0; i--) {
    if (steps[i].name !== "plan" || steps[i].result === undefined) continue;
    const r = parsePlanResult(steps[i].result);
    if (r) return r;
  }
  return null;
}

/** Completed steps (done/skipped) over the total. */
export function planProgress(plan: PlanData): { done: number; total: number } {
  const all = plan.phases.flatMap((p) => p.steps);
  return { done: all.filter((s) => s.status === "done" || s.status === "skipped").length, total: all.length };
}

/** Serializes a `PlanResult` back into the `plan` tool-result shape
 * (`{ok, path, plan}`) so `parsePlanResult` round-trips it. */
function planResultJson(r: PlanResult): string {
  return JSON.stringify({ ok: true, path: r.path, plan: r.plan });
}

/** Same plan state (field by field; key order and empty-vs-absent do not matter). */
function samePlan(a: PlanResult, b: PlanResult): boolean {
  if (a.path !== b.path) return false;
  const p = a.plan;
  const q = b.plan;
  if (p.title !== q.title || p.status !== q.status || p.current_phase !== q.current_phase) return false;
  if (p.log.length !== q.log.length || p.log.some((l, i) => l !== q.log[i])) return false;
  if (p.phases.length !== q.phases.length) return false;
  return p.phases.every((ph, i) => {
    const qh = q.phases[i];
    return ph.name === qh.name
      && ph.gate === qh.gate
      && (ph.exit_check ?? "") === (qh.exit_check ?? "")
      && ph.steps.length === qh.steps.length
      && ph.steps.every((s, j) => {
        const t = qh.steps[j];
        return s.id === t.id && s.text === t.text && s.status === t.status && (s.note ?? "") === (t.note ?? "");
      });
  });
}

/** Applies the fresh plan state (GET `/plans/plan`) to the last message that
 * displays a plan of the same path: replaces the `result` of the last `plan`
 * step in `tools`, or the `planResult` attached by the `done` fallback (same
 * precedence `LatestPlanCard` uses). Pure — returns the same array reference
 * when there is no such plan or the state is identical. */
export function applyFreshPlan(messages: Msg[], fresh: PlanResult): Msg[] {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "assistant") continue;
    const tools = m.tools ?? [];
    for (let j = tools.length - 1; j >= 0; j--) {
      if (tools[j].name !== "plan" || tools[j].result === undefined) continue;
      const r = parsePlanResult(tools[j].result);
      if (!r || r.path !== fresh.path) continue;
      if (samePlan(r, fresh)) return messages;
      const nextTools = tools.slice();
      nextTools[j] = { ...tools[j], result: planResultJson(fresh) };
      const next = messages.slice();
      next[i] = { ...m, tools: nextTools };
      return next;
    }
    const fb = m.planResult;
    if (fb && fb.path === fresh.path && !latestPlan(tools)) {
      if (samePlan(fb, fresh)) return messages;
      const next = messages.slice();
      next[i] = { ...m, planResult: fresh };
      return next;
    }
  }
  return messages;
}
