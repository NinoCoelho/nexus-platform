import type { ContextSnapshot } from "./ContextRing";
import type { RoutingMeta } from "../../apiRouting";
import { fmtBytes, t, type I18nKey } from "../../i18n";

export type MsgAttachment = { name: string; vaultPath: string; mime?: string };

/** Saída parcial acumulada de uma ferramenta em execução (`tool_progress`). */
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
  /** Saída parcial enquanto roda; some quando o resultado final chega. */
  progress?: ToolProgress;
};

export type BotRef = { id?: string; handle: string; name: string };

export type Msg = {
  role: "user" | "assistant";
  content: string;
  seq?: number;
  pinned?: boolean;
  feedback?: "up" | "down" | null;
  attachments?: MsgAttachment[];
  tools?: ToolStep[];
  /** Texto de raciocínio do modelo (evento `thinking` com texto). */
  reasoning?: string;
  /** Uma ferramenta rodou depois do último texto: o próximo trecho abre um novo parágrafo. */
  gapBeforeText?: boolean;
  /** Como o pedido foi lido (tier/domínio do gateway); mostrado na linha de raciocínio. */
  hint?: { tier?: string | null; domain?: string | null };
  /** Bot que respondeu quando difere do dono do chat (@menção). */
  bot?: BotRef | null;
  /** Passagem de bastão em chat de time (@handle de destino). */
  team_pass?: string;
  /** Metadados de roteamento do `done` (só na resposta recém-gerada). */
  routing?: RoutingMeta;
};

/** Mensagem enfileirada enquanto um turno roda (chip removível). */
export type QueuedItem = { qid: string; text: string };

/** Marco no fio da conversa (não é fala): compactação, contexto limpo.
 * `at` = quantas mensagens existiam quando aconteceu — o divisor entra
 * antes da mensagem de índice `at`. */
export type ThreadMark = { at: number; kind: "compacted" | "cleared"; text: string; archivedSid?: string };

/** Anexo no composer, antes do envio: sobe para o vault ao ser escolhido. */
export type PendingAttachment = {
  id: string;
  name: string;
  size: number;
  mime: string;
  progress: number; // 0–1
  path?: string; // vault_path quando o upload termina
  error?: string;
  preview?: string; // object URL para imagens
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

/** Conteúdo do histórico: string, ou partes multimodais {kind,text,vault_path}. */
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

export function humanSize(n: number): string {
  return fmtBytes(n);
}

/** Normaliza a ocupação vinda do core: `pct` pode chegar como fração (0–1)
 * e a janela pode vir 0 (worker antigo) — nesse caso deriva de usado/fração. */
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
  // Mensagens só-de-tool-call chegam com content null do banco, e multipart
  // chega como lista — nada disso é carimbável.
  if (!content || typeof content !== "string") return null;
  for (const [prefix, labelKey] of PARTIAL_STAMPS) {
    if (content === prefix || content.startsWith(prefix + " ")) {
      return { label: t(labelKey), rest: content.slice(prefix.length).trim() };
    }
  }
  return null;
}
