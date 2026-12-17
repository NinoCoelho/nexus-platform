// Cliente das rotas /workflows do engine (via gateway, sempre autenticado).
import { BASE, appFetch, httpError } from "../apps/http";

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
}
export interface RunStatus extends RunSummary {
  stages: Record<string, { status: StageStatus; attempt: number; error: string | null; ts: string }>;
}

/** 403 com `feature_disabled:can_workflows` = o grupo não tem a permissão. */
export class FeatureDisabledError extends Error {}
/** 422 de validação: o servidor devolve todos os problemas do manifesto. */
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
  if (!res.ok) throw await httpError(res);
  return (await res.json().catch(() => undefined)) as T;
}

const e = encodeURIComponent;

export const workflows = {
  list: () => call<{ workflows: WorkflowSummary[] }>("GET", "/workflows").then((r) => r.workflows),
  get: (id: string) => call<WorkflowDetail>("GET", `/workflows/${e(id)}`),
  save: (id: string, yaml: string) => call<{ ok: boolean; graph: Graph }>("PUT", `/workflows/${e(id)}`, { yaml }),
  validate: (yaml: string) => call<{ ok: boolean; errors: string[] }>("POST", "/workflows/validate", { yaml }),
  /** YAML -> JSON do editor visual (abre mesmo um manifesto que o validador recusa). */
  parse: (yaml: string) =>
    call<{ ok: boolean; doc: Record<string, unknown> | null; errors: string[] }>("POST", "/workflows/parse", { yaml }),
  /** JSON do editor visual -> YAML canônico (a ordem das chaves é mantida; comentários não). */
  render: (doc: Record<string, unknown>) =>
    call<{ yaml: string; errors: string[] }>("POST", "/workflows/render", { doc }),
  remove: (id: string) => call<{ ok: boolean }>("DELETE", `/workflows/${e(id)}`),
  setEnabled: (id: string, on: boolean) =>
    call<{ enabled: boolean; webhook_path: string | null }>("POST", `/workflows/${e(id)}/${on ? "enable" : "disable"}`),
  run: (id: string) => call<{ run_id: string }>("POST", `/workflows/${e(id)}/run`, { input: {} }),
  runs: (id: string) => call<{ runs: RunSummary[] }>("GET", `/workflows/${e(id)}/runs`).then((r) => r.runs),
  runStatus: (runId: string) => call<RunStatus>("GET", `/workflows/runs/${e(runId)}`),
  resume: (runId: string, answer: Record<string, unknown>) =>
    call<{ run_id: string }>("POST", `/workflows/runs/${e(runId)}/resume`, { answer }),
};

export const NEW_TEMPLATE = (id: string) => `id: ${id}
name: ${id}
triggers:
  - {type: manual}
stages:
  - id: step1
    type: tool
    tool: http_call
    args: {url: "https://example.com"}
`;
