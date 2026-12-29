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

/** What an automatic history entry records; which fields are set depends on `type`. */
export interface CardEvent {
  type: string;
  from?: string;
  to?: string;
  added?: string[];
  removed?: string[];
  completed?: boolean;
  reopened?: boolean;
  error?: string;
  retries?: number;
  /** User the agent acted for (author "agent"). */
  by?: string;
}

export interface CardComment {
  id: string;
  /** E-mail, "bot:<handle>", "agent", "webhook" or "system". */
  author: string;
  /** ISO-8601 UTC. */
  at: string;
  text: string;
  /** Set on automatic history entries; absent on comments someone wrote. */
  event?: CardEvent;
}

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
  /** E-mails (people) or "bot:<handle>" (a bot, which runs the card when assigned). */
  assignees?: string[];
  comments?: CardComment[];
  /** Human completion (ISO UTC + e-mail); independent of `status`, which is the agent's run. */
  completed_at?: string;
  completed_by?: string;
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
  /** Cards entering this lane are completed; leaving it reopens them. */
  done?: boolean;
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
  lanes: { id?: string; title: string; count: number; color?: string | null; done?: boolean }[];
}
/** A card found by the cross-board query (`POST /vault/kanban/query`). */
export interface CardHit {
  path: string; board_title: string; lane_id: string; lane_title: string; card_id: string;
  title: string; due?: string | null; priority?: Priority | null; assignees: string[];
  status?: CardStatus | null; completed: boolean; completed_at?: string | null;
  completed_by?: string | null; lane_done: boolean;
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
  /** true completes (moves to the first done lane, if any); false reopens. */
  completed?: boolean;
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
  addCard: (path: string, c: { lane: string; title: string; body?: string; due?: string | null; priority?: Priority | ""; labels?: string[]; assignees?: string[] }) =>
    call<Card>("POST", `/vault/kanban/cards?${q(path)}`, c),
  patchCard: (path: string, id: string, patch: CardPatch) =>
    call<Card>("PATCH", `/vault/kanban/cards/${e(id)}?${q(path)}`, patch),
  completeCard: (path: string, id: string) => call<Card>("POST", `/vault/kanban/cards/${e(id)}/complete?${q(path)}`),
  reopenCard: (path: string, id: string) => call<Card>("POST", `/vault/kanban/cards/${e(id)}/reopen?${q(path)}`),
  /** Cross-board search; the overview uses it with `assignee` + `completed:false`. */
  queryCards: (f: { assignee?: string; completed?: boolean; completed_after?: string; limit?: number }) =>
    call<{ hits: CardHit[] }>("POST", "/vault/kanban/query", f).then((r) => r.hits ?? []),
  addComment: (path: string, id: string, text: string) =>
    call<CardComment>("POST", `/vault/kanban/cards/${e(id)}/comments?${q(path)}`, { text }),
  deleteComment: (path: string, id: string, commentId: string) =>
    call<void>("DELETE", `/vault/kanban/cards/${e(id)}/comments/${e(commentId)}?${q(path)}`),
  deleteCard: (path: string, id: string) => call<void>("DELETE", `/vault/kanban/cards/${e(id)}?${q(path)}`),
  cancelCard: (path: string, id: string) => call<unknown>("POST", `/vault/kanban/cards/${e(id)}/cancel?${q(path)}`),
  retryCard: (path: string, id: string, mode: RetryMode = "restart") =>
    call<unknown>("POST", `/vault/kanban/cards/${e(id)}/retry?${q(path)}&mode=${mode}`),
  /** Runs the card in the background with the agent (uses the column's prompt/model). */
  dispatchCard: (path: string, id: string) =>
    call<{ session_id: string }>("POST", "/vault/dispatch", { path, card_id: id, mode: "background" }),
  addLane: (path: string, title: string) => call<Lane>("POST", `/vault/kanban/lanes?${q(path)}`, { title }),
  patchLane: (path: string, id: string, patch: { title?: string; prompt?: string | null; model?: string | null; bot?: string | null; wip_limit?: number | null; color?: string | null; done?: boolean; position?: number }) =>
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
