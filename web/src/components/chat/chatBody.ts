// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Corpo do POST /chat/stream, compartilhado por runTurn e enqueue para que o
// `mode` nunca mais fique de fora de um caminho (mensagem no meio do turno).

export type ChatBodyArgs = {
  text: string;
  botId: string;
  sessionId?: string | null;
  model?: string;
  mode?: string;
  reasoning?: string;
  attachments?: { vaultPath: string; mime?: string }[];
};

export function buildChatBody(a: ChatBodyArgs): Record<string, unknown> {
  const body: Record<string, unknown> = { message: a.text, surface: "web", project_id: a.botId };
  if (a.sessionId) body.session_id = a.sessionId;
  if (a.model) body.model = a.model;
  body.mode = a.mode || "auto";
  if (a.reasoning && a.reasoning !== "auto") body.inference = { reasoning: a.reasoning };
  if (a.attachments?.length) {
    body.attachments = a.attachments.map((x) => ({ vault_path: x.vaultPath, mime_type: x.mime }));
  }
  return body;
}
