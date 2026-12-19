// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Cliente das rotas /dashboards do worker (via gateway, sempre autenticado).
import { BASE, appFetch, httpError } from "../apps/http";
import type { Access, DashboardDoc } from "./editorModel";
import type { Snapshot } from "./model";
import { parseOutline, type OutlineSection } from "./slidesModel";

export interface DashboardListItem {
  id: string;
  title?: string;
  slug?: string;
  widgets?: number;
  access?: string;
  updated_at?: string;
  valid?: boolean;
  pending_approval?: PublishStatus["pending_approval"];
  publish_status?: PublishStatus | null;
}
export interface PublishStatus {
  status: "ok" | "error" | null;
  last_error?: string | null;
  last_error_code?: string | null;
  published_at?: string | null;
  /** Alteração feita fora da tela (agente/arquivo) que só vai ao ar após um humano aprovar. Ausente em core antigo. */
  pending_approval?: { reason?: string; requested_mode?: string | null; changed_widgets?: string[]; changed_files?: string[] } | null;
}
export interface AppWidget { id: string; title?: string | null; viz_type?: string | null; size?: string | null; query_tables?: string[] | null }

/** Falha HTTP com o status e o `detail` bruto (para mapear 403/502 em mensagens claras). */
export class DashboardApiError extends Error {
  constructor(public status: number, public detail: unknown, message: string) { super(message); }
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await appFetch(`${BASE}/dashboards${url}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const raw = (await res.clone().json().catch(() => null)) as { detail?: unknown } | null;
    const detail = raw?.detail;
    const d = (detail && typeof detail === "object" ? detail : {}) as { message?: unknown; errors?: unknown };
    const msg = typeof d.message === "string" ? d.message
      : Array.isArray(d.errors) ? d.errors.map(String).join("; ")
      : (await httpError(res)).message;
    throw new DashboardApiError(res.status, detail, msg);
  }
  return (await res.json().catch(() => undefined)) as T;
}

const enc = encodeURIComponent;
type View = { dashboard: DashboardDoc };

export const dashboards = {
  list: () => call<{ dashboards: DashboardListItem[] }>("GET", "").then((r) => r.dashboards),
  create: (title: string) => call<View>("POST", "", { title }).then((r) => r.dashboard),
  get: (id: string) => call<View & { publish_status: PublishStatus }>("GET", `/${enc(id)}`),
  rename: (id: string, title: string) => call<View>("PATCH", `/${enc(id)}`, { title }).then((r) => r.dashboard),
  setRefresh: (id: string, refresh: string) => call<View>("PATCH", `/${enc(id)}`, { refresh }).then((r) => r.dashboard),
  refreshNow: (id: string) => call<unknown>("POST", `/${enc(id)}/refresh`),
  approve: (id: string) => call<{ ok: boolean }>("POST", `/${enc(id)}/approve`),
  remove: (id: string) => call<{ ok: boolean }>("DELETE", `/${enc(id)}`),
  snapshot: (id: string) => call<{ snapshot: Snapshot; publish_status: PublishStatus }>("GET", `/${enc(id)}/snapshot`),
  setAccess: (id: string, access: Pick<Access, "mode" | "groups" | "users">) =>
    call<View>("PUT", `/${enc(id)}/access`, access).then((r) => r.dashboard),
  publish: (id: string) => call<{ ok: boolean; slug: string; url?: string }>("POST", `/${enc(id)}/publish`),
  unpublish: (id: string) => call<View>("POST", `/${enc(id)}/unpublish`).then((r) => r.dashboard),
  regenerateSlug: (id: string) => call<View>("POST", `/${enc(id)}/regenerate-slug`).then((r) => r.dashboard),
  addWidget: (id: string, widget: Record<string, unknown>) => call<View>("POST", `/${enc(id)}/widgets`, widget).then((r) => r.dashboard),
  updateWidget: (id: string, wid: string, patch: Record<string, unknown>) =>
    call<View>("PATCH", `/${enc(id)}/widgets/${enc(wid)}`, patch).then((r) => r.dashboard),
  removeWidget: (id: string, wid: string) => call<View>("DELETE", `/${enc(id)}/widgets/${enc(wid)}`).then((r) => r.dashboard),
  appWidgets: (folder: string) =>
    call<{ widgets: AppWidget[] }>("GET", `/app-widgets?folder=${enc(folder)}`).then((r) => r.widgets),
  mdOutline: (path: string): Promise<OutlineSection[]> =>
    call<{ sections?: unknown }>("GET", `/md-outline?path=${enc(path)}`).then((r) => parseOutline(r.sections)),
  importWidget: (id: string, folder: string, widgetId: string) =>
    call<View>("POST", `/${enc(id)}/import-widget`, { folder, widget_id: widgetId }).then((r) => r.dashboard),
};

/** Diretório do gateway (fora de /api): qualquer usuário com `can_dashboards`. 403/429/422 viram DashboardApiError com o status. */
async function directory<T>(kind: "groups" | "users", q: string, limit: number, signal?: AbortSignal): Promise<T> {
  const res = await appFetch(`/directory/${kind}?q=${enc(q)}&limit=${limit}`, { signal });
  if (!res.ok) {
    const raw = (await res.clone().json().catch(() => null)) as { detail?: unknown } | null;
    throw new DashboardApiError(res.status, raw?.detail, (await httpError(res)).message);
  }
  return (await res.json()) as T;
}

export const directoryApi = {
  groups: (q: string, signal?: AbortSignal) =>
    directory<{ groups: { id: string; name: string }[] }>("groups", q, 200, signal).then((r) => r.groups),
  users: (q: string, signal?: AbortSignal) =>
    directory<{ users: { id: string; display_name?: string | null; email?: string | null }[] }>("users", q, 50, signal).then((r) => r.users),
};
