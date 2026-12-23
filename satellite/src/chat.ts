// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Chat tab state. The Rust side (src-tauri/src/pointchat) streams `pointchat-event`s; this file turns
// them into messages. Kept free of the DOM so it can be unit-tested.

import type { Bot } from "./route.ts";

/** A bot the quick chat suggests handing the question to (validated by the Rust side). */
export interface Suggestion { bot: string; label: string; message: string }

/** Action items proposed after a meeting; nothing is created until the user picks a destination and sends. */
export interface TodoCard {
  meetingId: string;
  items: { title: string; owner: string | null; due: string | null; context: string; on: boolean }[];
  state: "idle" | "loading" | "open" | "sending" | "done" | "error";
  boards: { path: string; title: string; lanes: { id: string; title: string }[] }[];
  calendars: { path: string; title: string }[];
  board: string; lane: string; calendar: string;
  result?: string;
}

export interface ChatMsg {
  /** u = user, a = assistant, t = small note (tool / routing), e = error, m = a sentence of the meeting transcript */
  role: "u" | "a" | "t" | "e" | "m";
  text: string;
  /** t: files to open (the meeting report, transcript, drafts) */
  links?: { label: string; path: string }[];
  /** t: action items found in the meeting, to send to a board / calendar */
  todo?: TodoCard;
  /** m: who said it */
  who?: string;
  /** assistant placeholder waiting for the first token */
  empty?: boolean;
  /** quick-chat answer: bots it proposes (the user decides by clicking) */
  suggestions?: Suggestion[];
  /** tool note: names of the tools used in this turn, merged into one line */
  tools?: string[];
}

/** What the user pointed at, waiting to travel with the next message. */
export interface PendingCtx {
  kind: string;
  app: string;
  label: string;
  chars: number;
  thumb: string;
  width: number;
  height: number;
  draft: string;
  submit: boolean;
}

/** Open `@`/`#`/`/` autocomplete list. */
export interface PickList {
  kind: "bot" | "file" | "cmd";
  /** shown text, inserted text */
  items: { label: string; sub: string; insert: string }[];
  active: number;
  start: number;
}

export interface ChatState {
  msgs: ChatMsg[];
  busy: boolean;
  ctx: PendingCtx | null;
  bots: Bot[];
  draft: string;
  pick: PickList | null;
  /** messages sent while a turn runs, in order: shown as chips above the composer until their turn starts */
  queue: string[];
}

export const newChat = (): ChatState => ({ msgs: [], busy: false, ctx: null, bots: [], draft: "", pick: null, queue: [] });

export type ErrKind = "unpaired" | "expired" | "novision" | "other";

/** Raw transport/auth/gateway text → something a person can act on. */
export function classifyError(detail: string): ErrKind {
  if (/^not_paired|HTTP 40[13]|device_revoked/.test(detail)) return "unpaired";
  if (/^auth:/.test(detail)) return "expired";
  if (/vision_unavailable|vision support/i.test(detail)) return "novision";
  return "other";
}

export interface ChatEvent {
  ev: string;
  data: Record<string, unknown>;
}

const last = (c: ChatState): ChatMsg | undefined => c.msgs[c.msgs.length - 1];

function dropEmptyPlaceholder(c: ChatState): void {
  const m = last(c);
  if (m && m.role === "a" && m.empty) c.msgs.pop();
}

/** Starts a turn: the user's message and a placeholder for the answer. */
export function beginTurn(c: ChatState, text: string): void {
  c.msgs.push({ role: "u", text });
  c.msgs.push({ role: "a", text: "", empty: true });
  c.busy = true;
}

/** A message sent while a turn is running: it waits as a chip and starts when its turn comes (`next` event). */
export function queueTurn(c: ChatState, text: string): void {
  c.queue.push(text);
}

/** Stop: whatever was waiting is dropped together with the running turn (the Rust side does the same). */
export function clearQueue(c: ChatState): void {
  c.queue = [];
}

/** Applies one streamed event. `fmtErr` turns the raw error detail into the text shown. */
export function applyEvent(c: ChatState, e: ChatEvent, fmtErr: (detail: string) => string, fmtNote: (kind: "tool" | "routed", d: Record<string, unknown>) => string): void {
  const d = e.data ?? {};
  switch (e.ev) {
    case "delta": {
      let m = last(c);
      if (!m || m.role !== "a") { m = { role: "a", text: "" }; c.msgs.push(m); }
      m.empty = false;
      m.text += String(d.text ?? "");
      break;
    }
    case "tool": {
      // one line per turn, not one per call: the web chat doesn't list every call either
      const name = String(d.name ?? d.tool ?? "");
      let note: ChatMsg | undefined;
      for (let i = c.msgs.length - 1; i >= 0 && c.msgs[i].role !== "u"; i--) {
        if (c.msgs[i].tools) { note = c.msgs[i]; break; }
      }
      if (note) {
        if (name && !note.tools!.includes(name)) note.tools!.push(name);
        note.text = fmtNote("tool", { name: note.tools!.join(", ") });
        break;
      }
      const wasEmpty = last(c)?.role === "a" && last(c)?.empty;
      dropEmptyPlaceholder(c);
      c.msgs.push({ role: "t", text: fmtNote("tool", { name }), tools: name ? [name] : [] });
      if (wasEmpty) c.msgs.push({ role: "a", text: "", empty: true });
      break;
    }
    case "routed": {
      // notes go before the answer being written: drop the placeholder first, it is re-added below
      const wasEmpty = last(c)?.role === "a" && last(c)?.empty;
      dropEmptyPlaceholder(c);
      c.msgs.push({ role: "t", text: fmtNote(e.ev, d) });
      if (wasEmpty) c.msgs.push({ role: "a", text: "", empty: true });
      break;
    }
    case "suggestions": {
      const items = (Array.isArray(d.items) ? d.items : []) as Suggestion[];
      for (let i = c.msgs.length - 1; i >= 0; i--) {
        if (c.msgs[i].role === "a") { c.msgs[i].suggestions = items; break; }
      }
      break;
    }
    case "done": {
      const reply = String(d.reply ?? "");
      const m = last(c);
      if (reply && m && m.role === "a" && (m.empty || !m.text)) { m.text = reply; m.empty = false; }
      else if (reply && (!m || m.role !== "a")) c.msgs.push({ role: "a", text: reply });
      break;
    }
    case "error": {
      dropEmptyPlaceholder(c);
      c.msgs.push({ role: "e", text: fmtErr(String(d.detail ?? d.reason ?? "unknown")) });
      break;
    }
    case "end": {
      dropEmptyPlaceholder(c);
      c.busy = false;
      break;
    }
    case "next": {
      // the Rust side started the oldest queued message
      const text = c.queue.shift();
      if (text !== undefined) beginTurn(c, text);
      break;
    }
  }
}
