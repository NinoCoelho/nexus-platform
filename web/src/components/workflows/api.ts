// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Cliente das rotas /workflows do engine (via gateway, sempre autenticado).
import { BASE, appFetch, httpError } from "../apps/http";
import type { JsonSchema } from "./editor/schema";

export type StageStatus = "PENDING" | "RUNNING" | "COMPLETED" | "SKIPPED" | "FAILED" | "PAUSED" | "ROLLED_BACK";

export interface WorkflowSummary {
  id: string;
  enabled: boolean;
  valid: boolean;
  name?: string;
  stages?: number;
  triggers?: string[];
  errors?: string[];
}
export interface GraphNode { id: string; type: string; run_if?: string | null }
export interface Graph {
  valid: boolean;
  errors: string[];
  triggers: { type: string }[];
  nodes: GraphNode[];
  edges: [string, string][];
}
export interface RunSummary { id: string; workflow_id: string; status: string; created_at: string; updated_at: string }
export interface WorkflowDetail {
  id: string;
  yaml: string;
  enabled: boolean;
  webhook_path: string | null;
  graph: Graph;
  runs: RunSummary[];
  /** "Automatic execution": data-changing steps run without asking. */
  auto_approve?: boolean;
  /** Steps that change data (`write`) or may (`maybe`: agent/MCP decide at run time). */
  writes?: { stage: string; kind: "write" | "maybe"; what: string }[];
  /** YOLO for scheduled agents is on: every workflow already runs without asking. */
  scheduled_yolo?: boolean;
}
export interface RunStatus extends RunSummary {
  /** What the run started with (`event` / `input` / `body`): real values to map `${trigger...}` from. */
  trigger?: { type?: string; event?: Record<string, unknown>; input?: Record<string, unknown>; body?: unknown };
  stages: Record<string, { status: StageStatus; attempt: number; error: string | null; ts: string; output?: unknown; session_id?: string; handled?: boolean }>;
}

export interface CatalogAction {
  id: string;
  label: string;
  description: string;
  schema: JsonSchema;
  binding: { type: string; tool?: string; server?: string };
  output_hint: string;
  /** Pode alterar algo fora do workflow: o teste avisa antes de executar. */
  mutating: boolean;
}
export interface Connector {
  id: string;
  name: string;
  icon: string;
  category: "native" | "tools" | "mcp";
  kind: "builtin" | "tool" | "mcp";
  auth: string;
  connected?: boolean;
  actions: CatalogAction[];
}
/** Curated suggestion of an MCP server not yet configured (shown in the step picker). */
export interface RecommendedMcp {
  id: string;
  name: string;
  icon: string;
  description: string;
  /** Endpoint hosted ou repo do servidor. */
  host: string;
  /** Substrings that identify a server already configured with that name. */
  match: string[];
}
export interface TriggerDef {
  label: string;
  description: string;
  config_schema: JsonSchema;
  event_shape: Record<string, string>;
  sample: Record<string, unknown>;
}

/** 403 with `feature_disabled:can_workflows` = the group lacks the permission. */
export class FeatureDisabledError extends Error {}
/** 404: the workflow (or run) no longer exists. */
export class NotFoundError extends Error {}
/** 422 validation: the server returns all the manifest's problems. */
export class ValidationFailed extends Error {
  constructor(public errors: string[]) { super(errors.join("; ")); }
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await appFetch(`${BASE}${url}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 403) {
    const text = await res.clone().text().catch(() => "");
    if (text.includes("can_workflows")) throw new FeatureDisabledError("can_workflows");
  }
  if (res.status === 422) {
    const body = (await res.clone().json().catch(() => null)) as { detail?: { errors?: string[] } } | null;
    if (body?.detail?.errors) throw new ValidationFailed(body.detail.errors);
  }
  if (res.status === 404) throw new NotFoundError((await httpError(res)).message);
  if (!res.ok) throw await httpError(res);
  return (await res.json().catch(() => undefined)) as T;
}

const e = encodeURIComponent;

export const workflows = {
  list: () => call<{ workflows: WorkflowSummary[] }>("GET", "/workflows").then((r) => r.workflows),
  get: (id: string) => call<WorkflowDetail>("GET", `/workflows/${e(id)}`),
  save: (id: string, yaml: string) => call<{ ok: boolean; graph: Graph }>("PUT", `/workflows/${e(id)}`, { yaml }),
  setAutoApprove: (id: string, on: boolean) =>
    call<{ auto_approve: boolean }>("PUT", `/workflows/${e(id)}/auto-approve`, { on }),
  validate: (yaml: string) => call<{ ok: boolean; errors: string[] }>("POST", "/workflows/validate", { yaml }),
  /** YAML -> visual editor JSON (opens even a manifest the validator rejects). */
  parse: (yaml: string) =>
    call<{ ok: boolean; doc: Record<string, unknown> | null; errors: string[] }>("POST", "/workflows/parse", { yaml }),
  /** Visual editor JSON -> canonical YAML (key order is kept; comments are not). */
  render: (doc: Record<string, unknown>) =>
    call<{ yaml: string; errors: string[] }>("POST", "/workflows/render", { doc }),
  remove: (id: string) => call<{ ok: boolean }>("DELETE", `/workflows/${e(id)}`),
  setEnabled: (id: string, on: boolean) =>
    call<{ enabled: boolean; webhook_path: string | null }>("POST", `/workflows/${e(id)}/${on ? "enable" : "disable"}`),
  /** `event`/`body`: sample trigger payload for tests (steps reading ${trigger.event.x} / ${trigger.body.x}).
   *  `test` (default): stages with a `pin` mapping return it instead of executing. */
  run: (id: string, input: Record<string, unknown> = {}, sample?: { event?: Record<string, unknown>; body?: Record<string, unknown> }, test = true) =>
    call<{ run_id: string }>("POST", `/workflows/${e(id)}/run`, { input, ...sample, test }),
  /** Tests a single isolated step: only it runs; upstream outputs come from the other steps' pins. */
  runStage: (id: string, sid: string, sample: { input?: Record<string, unknown>; event?: Record<string, unknown>; body?: Record<string, unknown> } = {}) =>
    call<{ run_id: string }>("POST", `/workflows/${e(id)}/stages/${e(sid)}/test`, { input: sample.input ?? {}, event: sample.event ?? null, body: sample.body ?? null }),
  /** Really runs a step, reusing the trigger and outputs of `fromRun` (incremental build). */
  testStage: (id: string, sid: string, sample: { input?: Record<string, unknown>; event?: Record<string, unknown>; body?: Record<string, unknown> } = {}, fromRun?: string | null) =>
    call<{ run_id: string }>("POST", `/workflows/${e(id)}/stages/${e(sid)}/test`, {
      ...(sample.input ? { input: sample.input } : {}), event: sample.event ?? null, body: sample.body ?? null, ...(fromRun ? { from_run: fromRun } : {}),
    }),
  /** Runs only the trigger with sample data; no step runs. */
  testTrigger: (id: string, sample: { input?: Record<string, unknown>; event?: Record<string, unknown>; body?: Record<string, unknown> } = {}) =>
    call<{ run_id: string }>("POST", `/workflows/${e(id)}/trigger/test`, { input: sample.input ?? {}, event: sample.event ?? null, body: sample.body ?? null }),
  connectors: () => call<{ connectors: Connector[]; recommended_mcp: RecommendedMcp[] }>("GET", "/workflows/connectors")
    .then((r) => ({ list: r.connectors, recommended: r.recommended_mcp ?? [] })),
  triggerCatalog: () => call<{ triggers: Record<string, TriggerDef> }>("GET", "/workflows/triggers/catalog").then((r) => r.triggers),
  rotateWebhook: (id: string) => call<{ webhook_path: string }>("POST", `/workflows/${e(id)}/webhook/rotate`),
  runs: (id: string) => call<{ runs: RunSummary[] }>("GET", `/workflows/${e(id)}/runs`).then((r) => r.runs),
  runStatus: (runId: string) => call<RunStatus>("GET", `/workflows/runs/${e(runId)}`),
  resume: (runId: string, answer: Record<string, unknown>) =>
    call<{ run_id: string }>("POST", `/workflows/runs/${e(runId)}/resume`, { answer }),
};
