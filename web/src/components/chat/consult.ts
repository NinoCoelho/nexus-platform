// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { BotRef, ConsultLive, Msg, ToolStep } from "./chatUtils";

/** Nome da tool com que o dono do chat consulta outro bot. */
export const CONSULT_TOOL = "bot_consult";

export type BotDialogEvent = {
  consult_id?: string;
  child_session_id?: string | null;
  bot?: BotRef;
  phase?: "ask" | "delta" | "tool" | "done" | "error";
  text?: string;
  error?: string;
  tool?: { name?: string; status?: "running" | "done"; call_id?: string | null };
};

/** Uma rodada do diálogo: o que o dono pediu e o que o bot respondeu. */
export type ConsultEntry = {
  id: string;
  handle: string;
  name?: string;
  ask: string;
  reply: string;
  tools: { name: string; status: "running" | "done" }[];
  status: "running" | "done" | "error";
  error?: string;
  childSessionId?: string;
};

const handleOf = (v: unknown) => String(v ?? "").trim().replace(/^@/, "").toLowerCase();

function argsOf(step: ToolStep): { bot: string; message: string } {
  const a = (step.args ?? {}) as Record<string, unknown>;
  return { bot: handleOf(a.bot), message: String(a.message ?? "") };
}

function resultOf(step: ToolStep): Record<string, unknown> | null {
  if (!step.result) return null;
  try {
    const v = JSON.parse(step.result);
    return v && typeof v === "object" ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

// Eventos do canal de sessão podem chegar antes do passo `tool` da própria
// chamada (são dois streams). Guardamos por consult_id até o passo aparecer.
const pending = new Map<string, ConsultLive & { handle: string }>();

function merge(live: ConsultLive | undefined, e: BotDialogEvent): ConsultLive {
  const cur: ConsultLive = live ?? { text: "", tools: [], status: "running" };
  const next: ConsultLive = {
    ...cur,
    bot: e.bot ?? cur.bot,
    childSessionId: e.child_session_id ?? cur.childSessionId,
  };
  switch (e.phase) {
    case "delta":
      next.text = cur.text + (e.text ?? "");
      break;
    case "tool": {
      const name = e.tool?.name ?? "tool";
      const tools = [...cur.tools];
      if (e.tool?.status === "done") {
        const i = tools.findIndex((t) => t.name === name && t.status === "running");
        if (i >= 0) tools[i] = { name, status: "done" };
        else tools.push({ name, status: "done" });
      } else tools.push({ name, status: "running" });
      next.tools = tools;
      break;
    }
    case "done":
      next.status = "done";
      if (e.text && e.text.length >= cur.text.length) next.text = e.text;
      next.tools = cur.tools.map((t) => ({ ...t, status: "done" as const }));
      break;
    case "error":
      next.status = "error";
      next.error = e.error;
      break;
  }
  return next;
}

/** Aplica um evento `bot_dialog` ao passo `bot_consult` correspondente da resposta em curso. */
export function applyBotDialog(prev: Msg[], e: BotDialogEvent): Msg[] {
  const id = e.consult_id;
  if (!id) return prev;
  const handle = handleOf(e.bot?.handle);
  const stash = pending.get(id);
  const last = prev[prev.length - 1];
  const steps = last?.role === "assistant" ? last.tools ?? [] : [];
  let idx = steps.findIndex((s) => s.name === CONSULT_TOOL && s.consult?.id === id);
  if (idx < 0) {
    idx = steps.findIndex(
      (s) => s.name === CONSULT_TOOL && s.status === "running" && !s.consult && argsOf(s).bot === handle,
    );
  }
  if (idx < 0) {
    pending.set(id, { ...merge(stash, e), id, handle });
    return prev;
  }
  pending.delete(id);
  const step = steps[idx];
  const consult: ConsultLive = { ...merge(stash ?? step.consult, e), id };
  const tools = [...steps];
  tools[idx] = { ...step, consult };
  return [...prev.slice(0, -1), { ...last, tools }];
}

/** Rodadas do diálogo a partir dos passos `bot_consult` (ao vivo ou do histórico). */
export function consultEntries(steps: ToolStep[]): ConsultEntry[] {
  return steps
    .filter((s) => s.name === CONSULT_TOOL)
    .map((s) => {
      const { bot, message } = argsOf(s);
      const res = resultOf(s);
      const resBot = (res?.bot ?? {}) as Record<string, unknown>;
      const live = s.consult;
      const reply = typeof res?.reply === "string" ? res.reply : live?.text ?? "";
      const failed = s.status === "error" || res?.ok === false || live?.status === "error";
      const running = !failed && s.status === "running";
      return {
        id: s.id,
        handle: handleOf(resBot.handle) || handleOf(live?.bot?.handle) || bot,
        name: (resBot.name as string | undefined) ?? live?.bot?.name,
        ask: message,
        reply,
        tools: live?.tools ?? [],
        status: failed ? "error" : running ? "running" : "done",
        error: failed ? String(res?.error ?? live?.error ?? "") : undefined,
        childSessionId: (res?.child_session_id as string | undefined) ?? live?.childSessionId,
      };
    });
}
