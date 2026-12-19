// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Resultado da ferramenta `plan`: parsing e progresso (funções puras).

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
  } catch { /* não é JSON: tenta repr Python */ }
  const m = t.match(/'text':\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")\s*[,}]/);
  const v = m?.[1] ?? m?.[2];
  return v !== undefined ? v.replace(/\\(['"\\])/g, "$1") : raw;
}

const STEP_STATUSES = ["open", "done", "skipped", "failed"];

/** Interpreta o JSON devolvido pela tool; null se não for um plano válido. */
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

/** Último resultado de `plan` válido entre os passos (ordem cronológica). */
export function latestPlan(steps: { name: string; result?: string }[]): PlanResult | null {
  for (let i = steps.length - 1; i >= 0; i--) {
    if (steps[i].name !== "plan" || steps[i].result === undefined) continue;
    const r = parsePlanResult(steps[i].result);
    if (r) return r;
  }
  return null;
}

/** Passos concluídos (done/skipped) sobre o total. */
export function planProgress(plan: PlanData): { done: number; total: number } {
  const all = plan.phases.flatMap((p) => p.steps);
  return { done: all.filter((s) => s.status === "done" || s.status === "skipped").length, total: all.length };
}
