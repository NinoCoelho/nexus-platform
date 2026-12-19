// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Saída parcial de ferramentas (evento SSE `tool_progress`) — lógica pura.
 * O gateway/worker publica `{tool, seq, stream, text}` enquanto o comando roda;
 * aqui acumulamos no passo em execução da linha do tempo. O resultado final
 * (`applyToolEvent`) descarta o bloco. */
import type { Msg, ToolProgress } from "./chatUtils";

/** Teto do buffer em memória por passo (cauda). Acima disso o começo é descartado. */
export const PROGRESS_BUFFER_MAX = 64 * 1024;
/** Quanto do fim aparece no bloco recolhido; o resto vai para "ver tudo". */
export const PROGRESS_PREVIEW_MAX = 4000;

export type ToolProgressEvent = { tool?: unknown; seq?: unknown; stream?: unknown; text?: unknown };

/** Acrescenta um chunk. `seq` repetido/antigo é ignorado (replay do canal). */
export function accumulateProgress(prev: ToolProgress | undefined, seq: number | undefined, text: string): ToolProgress {
  const base: ToolProgress = prev ?? { text: "", seq: -1, dropped: 0 };
  if (seq !== undefined && seq <= base.seq) return base;
  let next = base.text + text;
  let dropped = base.dropped;
  if (next.length > PROGRESS_BUFFER_MAX) {
    dropped += next.length - PROGRESS_BUFFER_MAX;
    next = next.slice(next.length - PROGRESS_BUFFER_MAX);
  }
  return { text: next, seq: seq ?? base.seq, dropped };
}

/** Parte visível do bloco recolhido: o fim da saída, cortado numa quebra de linha. */
export function previewOf(p: ToolProgress): { text: string; hidden: number } {
  if (p.text.length <= PROGRESS_PREVIEW_MAX) return { text: p.text, hidden: p.dropped };
  let cut = p.text.length - PROGRESS_PREVIEW_MAX;
  const nl = p.text.indexOf("\n", cut);
  if (nl !== -1 && nl - cut < 200) cut = nl + 1;
  return { text: p.text.slice(cut), hidden: p.dropped + cut };
}

/** Aplica um `tool_progress` ao passo em execução da última bolha do assistente.
 * Sem passo correspondente em execução, ignora (o resultado final já chegou). */
export function applyToolProgress(prev: Msg[], e: ToolProgressEvent): Msg[] {
  const text = typeof e.text === "string" ? e.text : "";
  if (!text) return prev;
  const last = prev[prev.length - 1];
  if (!last || last.role !== "assistant" || !last.tools?.length) return prev;
  const name = typeof e.tool === "string" ? e.tool : undefined;
  const seq = typeof e.seq === "number" ? e.seq : undefined;
  let idx = -1;
  for (let i = last.tools.length - 1; i >= 0; i--) {
    const s = last.tools[i];
    if (s.status === "running" && (!name || s.name === name)) { idx = i; break; }
  }
  if (idx < 0) return prev;
  const step = last.tools[idx];
  const progress = accumulateProgress(step.progress, seq, text);
  if (progress === step.progress) return prev;
  const tools = [...last.tools];
  tools[idx] = { ...step, progress };
  return [...prev.slice(0, -1), { ...last, tools }];
}
