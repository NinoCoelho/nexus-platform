// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { BotRef, Msg, MsgAttachment, ToolStep } from "./chatUtils";

export function splitHistoryContent(raw: unknown): { content: string; attachments?: MsgAttachment[] } {
  if (typeof raw === "string") return { content: raw };
  if (!Array.isArray(raw)) return { content: String(raw ?? "") };
  const texts: string[] = [];
  const atts: MsgAttachment[] = [];
  for (const part of raw as Array<{ kind?: string; text?: string; vault_path?: string; mime_type?: string }>) {
    if (part?.kind === "text" && typeof part.text === "string") texts.push(part.text);
    else if (typeof part?.vault_path === "string" && part.vault_path) {
      atts.push({
        name: part.vault_path.split("/").pop() ?? part.vault_path,
        vaultPath: part.vault_path,
        mime: part.mime_type,
      });
    }
  }
  return { content: texts.join("\n\n"), attachments: atts.length ? atts : undefined };
}


/** Mensagem como o servidor devolve em `GET /api/sessions/{id}?include_tools=1`. */
export type HistoryRow = {
  role: string;
  content: unknown;
  seq?: number;
  pinned?: boolean;
  feedback?: "up" | "down" | null;
  bot?: BotRef | null;
  team_pass?: string;
  tool_calls?: { id?: string; name?: string; arguments?: unknown }[] | null;
  tool_call_id?: string | null;
};

function parseArgs(raw: unknown): unknown {
  if (typeof raw !== "string") return raw;
  try { return JSON.parse(raw); } catch { return raw; }
}

function looksFailed(result: string): boolean {
  const head = result.trimStart();
  if (/^(error|erro)\b/i.test(head)) return true;
  if (!head.startsWith("{")) return false;
  try {
    const o = JSON.parse(head) as { ok?: unknown; error?: unknown };
    return o.ok === false || (typeof o.error === "string" && o.error !== "");
  } catch { return false; }
}

/**
 * Histórico do servidor → mensagens da tela, no mesmo formato do stream ao vivo:
 * **um balão de assistente por turno** (tudo entre duas falas do usuário), com
 * as ferramentas na linha do tempo e os trechos de texto na ordem em que saíram.
 * `seq`, fixado e feedback ficam os da última mensagem do turno — a resposta.
 */
export function historyToThread(rows: HistoryRow[]): { messages: Msg[]; dropped: number } {
  const resultOf = new Map<string, string>();
  for (const r of rows) {
    if (r.role === "tool" && r.tool_call_id) {
      resultOf.set(r.tool_call_id, typeof r.content === "string" ? r.content : JSON.stringify(r.content ?? ""));
    }
  }

  const out: Msg[] = [];
  let turn: Msg | null = null;
  // Perguntas sem nenhuma resposta em texto no turno (a compactação guardou a pergunta
  // e descartou a resposta): ficam fora da tela, o divisor de resumo as representa.
  const answered = new Set<Msg>();
  let current: Msg | null = null;

  for (const r of rows) {
    if (r.role === "user") {
      turn = null;
      current = {
        role: "user",
        ...splitHistoryContent(r.content),
        seq: r.seq, pinned: r.pinned, feedback: r.feedback ?? null, bot: r.bot ?? null, team_pass: r.team_pass,
      };
      out.push(current);
      continue;
    }
    if (r.role !== "assistant") continue;

    const text = splitHistoryContent(r.content).content;
    const steps: ToolStep[] = (r.tool_calls ?? []).map((tc, i) => {
      const result = tc.id ? resultOf.get(tc.id) : undefined;
      return {
        id: tc.id || `t${i}`,
        callId: tc.id,
        name: tc.name || "tool",
        args: parseArgs(tc.arguments),
        result,
        status: result !== undefined && looksFailed(result) ? "error" : "done",
        startedAt: 0,
      };
    });

    if (!turn) {
      turn = { role: "assistant", content: "" };
      out.push(turn);
    }
    const hadText = !!turn.content;
    if (steps.length) turn.tools = [...(turn.tools ?? []), ...steps];
    if (text && current) answered.add(current);
    if (text) {
      turn.content = hadText ? `${turn.content}\n\n${text}` : text;
    }
    turn.seq = r.seq;
    turn.pinned = r.pinned;
    turn.feedback = r.feedback ?? null;
    turn.bot = r.bot ?? null;
  }
  let lastUser: Msg | undefined;
  for (let i = out.length - 1; i >= 0 && !lastUser; i--) if (out[i].role === "user") lastUser = out[i];
  const messages: Msg[] = [];
  let dropped = 0;
  for (let i = 0; i < out.length; i++) {
    const m = out[i];
    if (m.role === "user" && m !== lastUser && !answered.has(m)) {
      dropped++;
      // leva junto o balão de ferramentas desse turno, se houver
      if (out[i + 1]?.role === "assistant" && !out[i + 1].content) i++;
      continue;
    }
    messages.push(m);
  }
  return { messages, dropped };
}

export const historyToMsgs = (rows: HistoryRow[]): Msg[] => historyToThread(rows).messages;
