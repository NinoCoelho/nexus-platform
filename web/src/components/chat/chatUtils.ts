import type { ContextSnapshot } from "./ContextRing";
import type { RoutingMeta } from "../../apiRouting";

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
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1).replace(".", ",")} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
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

const PARTIAL_STAMPS: [string, string][] = [
  [EMPTY_RESPONSE_STAMP, "O modelo não respondeu."],
  ["[cancelled]", "Turno cancelado."],
  ["[interrupted]", "Turno interrompido."],
  ["[context_overflow]", "O contexto estourou — limpe/compacte a conversa."],
  ["[message_too_large]", "A mensagem é grande demais para o modelo."],
  ["[llm_error]", "O modelo retornou um erro."],
  ["[crashed]", "O turno falhou inesperadamente."],
  ["[upstream_timeout]", "O modelo demorou demais e o turno expirou."],
  ["[rate_limited]", "Limite de requisições do provedor atingido."],
  ["[iteration_limit]", "O turno atingiu o limite de iterações."],
  ["[budget_exceeded]", "O orçamento de tokens do turno foi excedido."],
];
export function partialStamp(content: string | null | undefined): { label: string; rest: string } | null {
  // Mensagens só-de-tool-call chegam com content null do banco, e multipart
  // chega como lista — nada disso é carimbável.
  if (!content || typeof content !== "string") return null;
  for (const [prefix, label] of PARTIAL_STAMPS) {
    if (content === prefix || content.startsWith(prefix + " ")) {
      return { label, rest: content.slice(prefix.length).trim() };
    }
  }
  return null;
}
