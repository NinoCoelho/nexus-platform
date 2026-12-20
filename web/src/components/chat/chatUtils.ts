// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { ContextSnapshot } from "./ContextRing";
import type { RoutingMeta } from "../../apiRouting";
import type { PlanResult } from "./planModel";
export { splitHistoryContent } from "./history";
import { fmtBytes, t, type I18nKey } from "../../i18n";

export type MsgAttachment = { name: string; vaultPath: string; mime?: string };

/** Accumulated partial output of a running tool (`tool_progress`). */
export type ToolProgress = { text: string; seq: number; dropped: number };

/** Uma chamada de ferramenta no turno (linha da linha do tempo). */
export type ToolStep = {
  id: string;
  callId?: string;
  name: string;
  args?: unknown;
  result?: string;
  status: "running" | "done" | "error";
  startedAt: number;
  durationMs?: number;
  /** Partial output while running; disappears when the final result arrives. */
  progress?: ToolProgress;
  /** Only on `bot_consult` steps: the bot's reply arriving live. */
  consult?: ConsultLive;
};

export type BotRef = { id?: string; handle: string; name: string };

/** Live state of a `bot_consult` query (owner → other bot dialogue). */
export type ConsultLive = {
  /** Backend consult_id (one round). */
  id?: string;
  bot?: BotRef;
  text: string;
  tools: { name: string; status: "running" | "done" }[];
  status: "running" | "done" | "error";
  error?: string;
  childSessionId?: string;
};

export type Msg = {
  role: "user" | "assistant";
  content: string;
  seq?: number;
  pinned?: boolean;
  feedback?: "up" | "down" | null;
  attachments?: MsgAttachment[];
  tools?: ToolStep[];
  /** Model reasoning text (`thinking` event with text). */
  reasoning?: string;
  /** A tool ran after the last text: the next chunk opens a new paragraph. */
  gapBeforeText?: boolean;
  /** How the request was read (gateway tier/domain); shown in the reasoning line. */
  hint?: { tier?: string | null; domain?: string | null };
  /** Bot that replied when it differs from the chat owner (@mention). */
  bot?: BotRef | null;
  /** Handoff in a team chat (target @handle). */
  team_pass?: string;
  /** Routing metadata from `done` (only on a freshly generated reply). */
  routing?: RoutingMeta;
  /** Active plan delivered by the `done` event (no tool step carried it). */
  planResult?: PlanResult;
};

/** Message queued while a turn runs (removable chip). */
export type QueuedItem = { qid: string; text: string; mode?: string };

/** Milestone in the conversation thread (not an utterance): compaction, cleared context.
 * `at` = how many messages existed when it happened — the divider goes
 * before the message at index `at`. */
export type ThreadMark = { at: number; kind: "compacted" | "cleared"; text: string; archivedSid?: string };

/** Attachment in the composer, before sending: uploaded to the vault when chosen. */
export type PendingAttachment = {
  id: string;
  name: string;
  size: number;
  mime: string;
  progress: number; // 0–1
  path?: string; // vault_path quando o upload termina
  error?: string;
  preview?: string; // object URL for images
};

/** Pedido do agente (`ask_user`) aguardando resposta humana. */
export type UserRequest = {
  request_id: string;
  prompt: string;
  kind: "confirm" | "choice" | "text" | "form";
  choices?: string[] | null;
  default?: string | null;
  timeout_seconds?: number;
  fields?: import("../apps/types/form").FieldSchema[];
  form_title?: string | null;
  form_description?: string | null;
};

/** History content: string, or multimodal parts {kind,text,vault_path}. */

export function humanSize(n: number): string {
  return fmtBytes(n);
}

/** Normalizes the usage coming from the core: `pct` may arrive as a fraction (0–1)
 * and the window may be 0 (old worker) — in that case derive it from used/fraction. */
export function toSnapshot(
  used?: number,
  windowTokens?: number,
  pct?: number,
  zone?: string,
): ContextSnapshot | null {
  const u = Number(used ?? 0);
  let w = Number(windowTokens ?? 0);
  let frac = pct === undefined || pct === null ? NaN : Number(pct);
  if (frac > 1) frac = frac / 100;
  if (w <= 0 && frac > 0 && u > 0) w = Math.round(u / frac);
  if (w <= 0) return null;
  const p = u > 0 ? (u / w) * 100 : Number.isFinite(frac) ? frac * 100 : 0;
  return { used: u, window: w, pct: p, zone };
}

export const MAX_UPLOAD_BYTES = 32 * 1024 * 1024; // mesmo limite do vault/gateway

// Carimbos de turno parcial persistidos pelo backend (espelho de
// _PARTIAL_PREFIXES no server). Renderizam como aviso, nunca como fala.
export const EMPTY_RESPONSE_STAMP = "[empty_response]";

const PARTIAL_STAMPS: [string, I18nKey][] = [
  [EMPTY_RESPONSE_STAMP, "chat.stamp.empty_response"],
  ["[cancelled]", "chat.stamp.cancelled"],
  ["[interrupted]", "chat.stamp.interrupted"],
  ["[context_overflow]", "chat.stamp.context_overflow"],
  ["[message_too_large]", "chat.stamp.message_too_large"],
  ["[llm_error]", "chat.stamp.llm_error"],
  ["[crashed]", "chat.stamp.crashed"],
  ["[upstream_timeout]", "chat.stamp.upstream_timeout"],
  ["[rate_limited]", "chat.stamp.rate_limited"],
  ["[iteration_limit]", "chat.stamp.iteration_limit"],
  ["[budget_exceeded]", "chat.stamp.budget_exceeded"],
];
export function partialStamp(content: string | null | undefined): { label: string; rest: string } | null {
  // Tool-call-only messages arrive with null content from the DB, and multipart
  // arrives as a list — none of that can be stamped.
  if (!content || typeof content !== "string") return null;
  for (const [prefix, labelKey] of PARTIAL_STAMPS) {
    if (content === prefix || content.startsWith(prefix + " ")) {
      return { label: t(labelKey), rest: content.slice(prefix.length).trim() };
    }
  }
  return null;
}
