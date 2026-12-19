// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Result of the agent's `plan` tool: parsing and progress (pure functions).
// Port of web/src/components/chat/planModel.ts — keep the two in step.

const STEP_STATUSES = ["open", "done", "skipped", "failed"];

/** Old plans stored a step as a Python repr `{'id': '2.1', 'text': '...'}`. */
export function cleanStepText(raw) {
  const s = String(raw).trim();
  if (!s.startsWith("{") || !s.endsWith("}")) return String(raw);
  try {
    const d = JSON.parse(s);
    if (d && typeof d.text === "string") return d.text;
  } catch (_) { /* not JSON: try Python repr */ }
  const m = s.match(/'text':\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")\s*[,}]/);
  const v = m && (m[1] !== undefined ? m[1] : m[2]);
  return v !== undefined ? v.replace(/\\(['"\\])/g, "$1") : String(raw);
}

/** Parses the JSON returned by the tool; null if it is not a valid plan. */
export function parsePlanResult(raw) {
  let v = raw;
  if (typeof raw === "string") {
    try { v = JSON.parse(raw); } catch (_) { return null; }
  }
  if (!v || typeof v !== "object" || v.ok !== true || !v.plan || typeof v.plan !== "object") return null;
  const p = v.plan;
  if (typeof p.title !== "string" || typeof p.status !== "string" || !Array.isArray(p.phases)) return null;
  const phases = p.phases.map((ph) => ({
    name: String((ph && ph.name) || ""),
    gate: ph && ph.gate === "auto" ? "auto" : "user",
    exit_check: ph && typeof ph.exit_check === "string" ? ph.exit_check : "",
    steps: (Array.isArray(ph && ph.steps) ? ph.steps : []).map((s) => ({
      id: String((s && s.id) || ""),
      text: cleanStepText(String((s && s.text) || "")),
      status: STEP_STATUSES.includes(s && s.status) ? s.status : "open",
      note: s && typeof s.note === "string" ? s.note : "",
    })),
  }));
  return {
    path: typeof v.path === "string" ? v.path : "",
    plan: {
      title: p.title,
      status: p.status,
      current_phase: Number(p.current_phase) || 1,
      phases,
    },
  };
}

/** Completed steps (done/skipped) over the total. */
export function planProgress(plan) {
  const all = plan.phases.flatMap((p) => p.steps);
  return {
    done: all.filter((s) => s.status === "done" || s.status === "skipped").length,
    total: all.length,
  };
}

/** First open step of the current phase, else of any phase (the one the agent is on). */
export function activeStepId(plan) {
  const openIn = (ph) => {
    const s = ph && ph.steps.find((x) => x.status === "open");
    return s ? s.id : null;
  };
  const cur = openIn(plan.phases[plan.current_phase - 1]);
  if (cur) return cur;
  for (const ph of plan.phases) {
    const id = openIn(ph);
    if (id) return id;
  }
  return null;
}
