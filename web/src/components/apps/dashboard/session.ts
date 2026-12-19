// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Acesso a sessões de chat usado pelo dashboard (operações, assistente,
 * bolha de chat). Fala com o gateway via `api()` autenticado; o canal de
 * eventos usa SSE por fetch (EventSource não envia Authorization).
 */
import { api, sseStream } from "../../../api";
import { subscribeSse } from "../http";

export interface SessionMsg {
  role: "user" | "assistant" | "tool";
  content: string;
  tool_calls?: unknown;
  tool_call_id?: string;
}

export function getSession(id: string): Promise<{ messages: SessionMsg[] }> {
  return api("GET", `/api/sessions/${encodeURIComponent(id)}?include_tools=1`);
}

export async function deleteSession(id: string): Promise<void> {
  await api("DELETE", `/api/sessions/${encodeURIComponent(id)}`);
}

/** Marcador que o servidor põe em mensagens-semente que não viram balão. */
export const HIDDEN_SEED_MARKER = "<!-- nx:hidden-seed -->";

export type SessionEventHandler = (kind: string, data: Record<string, unknown>) => void;

/** Canal de eventos de uma sessão. Devolve a função que encerra a assinatura. */
export function subscribeSession(sessionId: string, onEvent: SessionEventHandler): () => void {
  return subscribeSse(`/api/chat/${encodeURIComponent(sessionId)}/events`, onEvent);
}

/**
 * Executa um turno de chat (POST /api/chat/stream) e entrega os frames já
 * decodificados. Resolve quando o turno termina (`done`/`turn_settled`).
 */
export async function runChatTurn(
  sessionId: string,
  message: string,
  onFrame: (kind: string, data: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  const payload = { message, surface: "web", session_id: sessionId };
  for await (const frame of sseStream("POST", "/api/chat/stream", payload, signal)) {
    let obj: Record<string, unknown>;
    try {
      obj = JSON.parse(frame.data) as Record<string, unknown>;
    } catch {
      continue;
    }
    const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined) ?? "message";
    onFrame(kind, obj);
    if (kind === "done" || kind === "turn_settled") break;
  }
}
