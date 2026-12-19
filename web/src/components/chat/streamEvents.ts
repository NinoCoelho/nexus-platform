// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Pure reducers over the message list, used by the stream loop.
 * All operate on the LAST assistant message (the bubble of the turn in progress). */
import type { Msg, ToolStep } from "./chatUtils";
import { t } from "../../i18n";

export type ToolEvent = {
  name?: string;
  args?: unknown;
  result?: unknown;
  result_preview?: unknown;
  call_id?: string;
};

export function patchLastAssistant(prev: Msg[], fn: (m: Msg) => Msg): Msg[] {
  const last = prev[prev.length - 1];
  if (last && last.role === "assistant") return [...prev.slice(0, -1), fn(last)];
  return [...prev, fn({ role: "assistant", content: "" })];
}

export const appendDelta = (prev: Msg[], text: string) =>
  patchLastAssistant(prev, (m) => {
    // Text that resumes after a tool must not stick to the previous one
    // ("…references).Core read"): open a new paragraph.
    const glue = m.gapBeforeText && m.content && !/\s$/.test(m.content) && !/^\s/.test(text) ? "\n\n" : "";
    return { ...m, content: m.content + glue + text, gapBeforeText: false };
  });

export const setMsgHint = (prev: Msg[], hint: { tier?: string | null; domain?: string | null }) =>
  patchLastAssistant(prev, (m) => ({ ...m, hint }));

export const appendReasoning = (prev: Msg[], text: string) =>
  patchLastAssistant(prev, (m) => ({ ...m, reasoning: (m.reasoning ?? "") + text }));

export const setBot = (prev: Msg[], bot: Msg["bot"]) =>
  patchLastAssistant(prev, (m) => ({ ...m, bot }));

/** An empty assistant bubble (no text or tools) is noise — remove it. */
export function dropEmptyAssistant(prev: Msg[]): Msg[] {
  const last = prev[prev.length - 1];
  return last && last.role === "assistant" && !last.content && !last.tools?.length
    ? prev.slice(0, -1)
    : prev;
}

function asText(v: unknown): string | undefined {
  if (v == null) return undefined;
  return typeof v === "string" ? v : JSON.stringify(v);
}

/** Heuristic: the engine returns tool errors as text/JSON. */
function looksLikeError(result: string | undefined): boolean {
  if (!result) return false;
  const head = result.trimStart();
  if (/^(error|erro)\b/i.test(head)) return true;
  if (head.startsWith("{")) {
    try {
      const o = JSON.parse(head) as { ok?: unknown; error?: unknown };
      return o.ok === false || (typeof o.error === "string" && o.error !== "");
    } catch { /* truncated preview — not a confirmed error */ }
  }
  return false;
}

/** `tool` event: no result = start; with a result = end of the call. */
export function applyToolEvent(prev: Msg[], e: ToolEvent, now = Date.now()): Msg[] {
  const name = e.name || t("chat.tools.fallbackName");
  const result = asText(e.result ?? e.result_preview);
  return patchLastAssistant(prev, (m) => {
    const tools = [...(m.tools ?? [])];
    if (result === undefined) {
      const step: ToolStep = {
        id: e.call_id || `t${tools.length}`,
        callId: e.call_id,
        name,
        args: e.args,
        status: "running",
        startedAt: now,
      };
      return { ...m, tools: [...tools, step], gapBeforeText: m.content ? true : m.gapBeforeText };
    }
    let idx = -1;
    for (let i = tools.length - 1; i >= 0; i--) {
      const s = tools[i];
      const same = e.call_id ? s.callId === e.call_id : s.name === name;
      if (s.status === "running" && same) { idx = i; break; }
    }
    const done = (s: ToolStep): ToolStep => ({
      ...s,
      result,
      status: looksLikeError(result) ? "error" : "done",
      durationMs: now - s.startedAt,
      progress: undefined, // the final result replaces the partial output
    });
    if (idx >= 0) tools[idx] = done(tools[idx]);
    else tools.push(done({ id: `t${tools.length}`, callId: e.call_id, name, args: e.args, status: "running", startedAt: now }));
    return { ...m, tools };
  });
}

/** End of turn: nothing stays "running" forever. */
export function settleTools(prev: Msg[], now = Date.now()): Msg[] {
  return prev.map((m) =>
    m.tools?.some((s) => s.status === "running")
      ? {
          ...m,
          tools: m.tools.map((s) =>
            s.status === "running"
              ? { ...s, status: "done" as const, durationMs: now - s.startedAt, progress: undefined }
              : s,
          ),
        }
      : m,
  );
}
