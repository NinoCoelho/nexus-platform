// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Cliente das rotas /vault/kanban* do engine (via gateway, sempre autenticado).
import { BASE, appFetch, httpError } from "../apps/http";

export type CardStatus = "running" | "done" | "failed";
export type CardError = "iteration_limit" | "exception" | "incomplete" | "cancelled";
export type RetryMode = "continue" | "restart";
export type Priority = "low" | "med" | "high" | "urgent";

export interface Card {
  id: string;
  title: string;
  body?: string;
  session_id?: string;
  status?: CardStatus;
  /** Automatic "continue" attempts already spent in this run. */
  retries?: number;
  /** Reason for the last failure. */
  error?: CardError;
  due?: string;
  priority?: Priority;
  labels?: string[];
  assignees?: string[];
}
export interface Lane {
  id: string;
  title: string;
  cards: Card[];
  prompt?: string;
  model?: string;
  bot?: string;
  wip_limit?: number;
  color?: string;
}
export interface Board {
  path: string;
  title: string;
  lanes: Lane[];
  board_prompt?: string;
  card_max_retries?: number;
  card_max_iterations?: number;
}
export interface BoardStats {
  total: number;
  done: number;
  running: number;
  failed: number;
  overdue: number;
  lanes: { title: string; count: number; color?: string | null }[];
}
export interface BoardSummary { path: string; title: string; stats?: BoardStats }
export interface WebhookInfo { enabled: boolean; url: string | null; token: string | null }

export interface CardPatch {
  title?: string;
  body?: string;
  lane?: string;
  position?: number;
  due?: string | null;
  priority?: Priority | "" | null;
  labels?: string[];
  assignees?: string[];
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await appFetch(`${BASE}${url}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    throw await httpError(res);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json().catch(() => undefined)) as T;
}

const q = (path: string) => `path=${encodeURIComponent(path)}`;
const e = encodeURIComponent;

export const kanban = {
  listBoards: () => call<{ boards: BoardSummary[] }>("GET", "/vault/kanban/boards").then((r) => r.boards ?? []),
  getBoard: (path: string) => call<Board>("GET", `/vault/kanban?${q(path)}`),
  createBoard: (path: string, title: string, columns: string[]) =>
    call<Board>("POST", "/vault/kanban", { path, title, columns }),
  /** Apaga o arquivo do board no vault. */
  deleteBoard: (path: string) => call<void>("DELETE", `/vault/file?${q(path)}`),
  /** Moves/renames the board file (generic vault route). */
  moveBoard: (from: string, to: string) => call<void>("POST", "/vault/move", { from, to }),
  patchBoard: (path: string, patch: { title?: string; board_prompt?: string | null; card_max_retries?: number | null; card_max_iterations?: number | null }) =>
    call<Board>("PATCH", `/vault/kanban?${q(path)}`, patch),
  addCard: (path: string, c: { lane: string; title: string; body?: string }) =>
    call<Card>("POST", `/vault/kanban/cards?${q(path)}`, c),
  patchCard: (path: string, id: string, patch: CardPatch) =>
    call<Card>("PATCH", `/vault/kanban/cards/${e(id)}?${q(path)}`, patch),
  deleteCard: (path: string, id: string) => call<void>("DELETE", `/vault/kanban/cards/${e(id)}?${q(path)}`),
  cancelCard: (path: string, id: string) => call<unknown>("POST", `/vault/kanban/cards/${e(id)}/cancel?${q(path)}`),
  retryCard: (path: string, id: string, mode: RetryMode = "restart") =>
    call<unknown>("POST", `/vault/kanban/cards/${e(id)}/retry?${q(path)}&mode=${mode}`),
  /** Runs the card in the background with the agent (uses the column's prompt/model). */
  dispatchCard: (path: string, id: string) =>
    call<{ session_id: string }>("POST", "/vault/dispatch", { path, card_id: id, mode: "background" }),
  addLane: (path: string, title: string) => call<Lane>("POST", `/vault/kanban/lanes?${q(path)}`, { title }),
  patchLane: (path: string, id: string, patch: { title?: string; prompt?: string | null; model?: string | null; bot?: string | null; wip_limit?: number | null; color?: string | null; position?: number }) =>
    call<Lane>("PATCH", `/vault/kanban/lanes/${e(id)}?${q(path)}`, patch),
  deleteLane: (path: string, id: string) => call<void>("DELETE", `/vault/kanban/lanes/${e(id)}?${q(path)}`),
  getWebhook: (path: string, id: string) => call<WebhookInfo>("GET", `/vault/kanban/lanes/${e(id)}/webhook?${q(path)}`),
  setWebhook: (path: string, id: string, enabled: boolean) =>
    call<WebhookInfo>("POST", `/vault/kanban/lanes/${e(id)}/webhook?${q(path)}`, { enabled }),
  deleteWebhook: (path: string, id: string) =>
    call<{ ok: boolean }>("DELETE", `/vault/kanban/lanes/${e(id)}/webhook?${q(path)}`),
  models: () => call<{ available_models?: string[] }>("GET", "/routing").then((r) => r.available_models ?? []),
  sessions: (path: string, cardId: string) =>
    call<{ id: string; title: string; model: string | null; updated_at: string }[]>(
      "GET", `/vault/dispatch/sessions?${q(path)}&card_id=${e(cardId)}`,
    ).catch(() => []),
  session: (id: string) =>
    call<{ messages: SessionMsg[] }>("GET", `/sessions/${e(id)}?include_tools=true&limit=0`),
};

export interface SessionMsg {
  role: string;
  content?: string | null;
  tool_calls?: { id?: string; name?: string; arguments?: unknown }[] | null;
  tool_call_id?: string | null;
}
