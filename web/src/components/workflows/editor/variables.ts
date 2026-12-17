// Variables a step can reference: the trigger's event fields and the outputs of the steps
// that run before it. Mirrors what the engine puts in the template environment.

export interface Variable { token: string; label: string; group: "trigger" | "step"; stage?: string; hint?: string }

interface StageLike { id: string; type: string; run_after?: string[]; choose?: string[]; [k: string]: unknown }
interface TriggerDef { event_shape: Record<string, string> }

const EVENT_TYPES = new Set(["kanban", "vault", "flow", "hook", "satellite"]);
const TOP_LEVEL: Record<string, string[]> = { manual: ["input"], api: ["input"], webhook: ["body"] };

const OUTPUTS: Record<string, string[]> = {
  tool: ["result"], mcp_tool: ["result"], agent: ["text"], subflow: ["run_id", "outputs"], wait: ["waited_s"],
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

/** Insert text at the caret of an input/textarea value, returning the new value and caret. */
export function insertAt(value: string, token: string, start: number, end: number): { value: string; caret: number } {
  const s = Math.max(0, Math.min(start, value.length)), e = Math.max(s, Math.min(end, value.length));
  return { value: value.slice(0, s) + token + value.slice(e), caret: s + token.length };
}
