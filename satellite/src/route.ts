// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Who gets a chat message: the first `@handle` that names a known bot; nobody named = the quick chat
// (cheap read-only LLM, never a bot).
// Mirrors `route()` in src-tauri/src/pointchat/chat.rs and public/route.js — keep them in step.

export interface Bot {
  id: string;
  kind: string;
  name: string;
  handle: string;
  session_id: string;
}

export interface Routed {
  bot: Bot;
  explicit: boolean;
}

export function route(bots: readonly Bot[], text: string): Routed | null {
  const re = /(?:^|\s)@([\p{L}\p{N}_.\-]+)/gu;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text || ""))) {
    const h = m[1].replace(/[.\-]+$/, "").toLowerCase();
    const bot = bots.find((b) => b.handle && b.handle.toLowerCase() === h);
    if (bot) return { bot, explicit: true };
  }
  return null;
}

export interface Trigger { kind: "bot" | "file" | "cmd"; query: string; start: number }

/** `@name` / `#file` (or `#"path with spaces`) right before the caret — same grammar as the web composer. */
export function pickTrigger(before: string): Trigger | null {
  const c = /^\/([\p{L}-]*)$/u.exec(before);
  if (c) return { kind: "cmd", query: c[1].toLowerCase(), start: 0 };
  const h = /(^|\s)#("[^"\n]*|[^\s#"]*)$/.exec(before);
  if (h) return { kind: "file", query: h[2].replace(/^"/, "").toLowerCase(), start: before.length - h[2].length - 1 };
  const m = /(^|\s)@([\p{L}\p{N}_.\-]*)$/u.exec(before);
  if (m) return { kind: "bot", query: m[2].toLowerCase(), start: before.length - m[2].length - 1 };
  return null;
}

export function botMatches(bots: readonly Bot[], query: string, max = 6): Bot[] {
  const q = query.toLowerCase();
  const hit = (b: Bot) => !!b.handle && (b.handle.toLowerCase().includes(q) || b.name.toLowerCase().includes(q));
  const rank = (b: Bot) => (b.handle.toLowerCase().startsWith(q) ? 0 : 1);
  return bots.filter(hit).sort((a, b) => rank(a) - rank(b)).slice(0, max);
}

/** Text inserted for a file: quoted when the path has a space. */
export const fileInsert = (path: string): string => (/\s/.test(path) ? `#"${path}"` : `#${path}`);

/** Replaces the trigger (from `start` to `caret`) with `insert` + a space. */
export function applyPick(text: string, caret: number, trig: Trigger, insert: string): { text: string; caret: number } {
  const next = text.slice(0, trig.start) + insert + " " + text.slice(caret);
  return { text: next, caret: trig.start + insert.length + 1 };
}

/** Chat commands typed as `/name` (alone in the message). Mirrors public/route.js. */
export const COMMANDS = [{ name: "clear", aliases: ["new", "zerar", "limpar", "reset"] }] as const;

export function cmdMatches(query: string): (typeof COMMANDS)[number][] {
  const q = query.toLowerCase();
  return COMMANDS.filter((c) => c.name.startsWith(q) || c.aliases.some((a) => a.startsWith(q)));
}

/** The command a whole message is (`/clear`, `/zerar`, …), or null. */
export function parseCommand(text: string): "clear" | null {
  const m = /^\/([\p{L}-]+)$/u.exec((text || "").trim());
  if (!m) return null;
  const n = m[1].toLowerCase();
  return COMMANDS.some((c) => c.name === n || (c.aliases as readonly string[]).includes(n)) ? "clear" : null;
}

export const botLabel = (r: Routed): string => `${r.bot.kind === "coordinator" ? "★ " : ""}@${r.bot.handle}`;
