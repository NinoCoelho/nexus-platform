// Cliente das rotas de sessão — overview + ações (archive / clear-context).
//
// Os tipos são locais a este módulo (types.ts é de outro agente). Os paths
// seguem o que existe hoje em core/src/nexus/server/routes/sessions.py,
// proxados pelo gateway em /api/{path} (server/src/nexus_platform_server/proxy.py):
//   GET  /api/sessions/overview?limit=N        → { sessions: [...] }  (a implementar no backend)
//   PATCH /api/sessions/{sid}/archive          → 204, body {"archived": bool}
//   POST  /api/sessions/archive-bulk          → {"archived": n}, body {"session_ids": [...]}
//   POST  /api/sessions/{sid}/clear-context   → {"session_id" (novo), "archived" (antigo), "rotated", "summarized"}

import { api, ApiError } from "./api";

/** Uma sessão no overview — contrato pinado com o backend (GET /api/sessions/overview). */
export type SessionOverview = {
  session_id: string;
  user_id: string;
  email: string;
  bot_id: string | null;
  bot_name: string | null;
  title: string;
  last_message_preview: string;
  created_at: string;
  last_activity: string;
  archived: boolean;
  running: boolean;
  tokens: number;
  cost_usd: number;
  calls: number;
};

/** Resultado de POST /api/sessions/{sid}/clear-context. */
export type ClearContextResult = {
  session_id: string;
  archived: string;
  rotated: boolean;
  summarized?: boolean;
};

/** Busca o overview de sessões. 404 = backend ainda não publica o endpoint. */
export async function fetchSessionsOverview(limit = 200): Promise<SessionOverview[]> {
  const data = await api<{ sessions?: SessionOverview[] }>(
    "GET",
    `/api/sessions/overview?limit=${limit}`,
  );
  return Array.isArray(data.sessions) ? data.sessions : [];
}

/** Arquiva ou restaura uma sessão (PATCH — soft-hide, restaurável). */
export async function archiveSession(sessionId: string, archived: boolean): Promise<void> {
  await api("PATCH", `/api/sessions/${encodeURIComponent(sessionId)}/archive`, { archived });
}

/** Arquiva em massa (POST dedicado do worker). Ignora ids inexistentes. */
export async function archiveSessionsBulk(sessionIds: string[]): Promise<number> {
  const data = await api<{ archived?: number }>("POST", "/api/sessions/archive-bulk", {
    session_ids: sessionIds,
  });
  return data.archived ?? 0;
}

/**
 * Limpa o contexto: arquiva a conversa atual e cria um thread sucessor com
 * a memória da sessão. 409 quando há um turno em andamento na sessão.
 */
export async function clearSessionContext(sessionId: string): Promise<ClearContextResult> {
  return api<ClearContextResult>(
    "POST",
    `/api/sessions/${encodeURIComponent(sessionId)}/clear-context`,
  );
}

/** Mensagem pt-BR legível para banner — 404 tem texto próprio (endpoint futuro). */
export function describeSessionError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404) {
      return "O backend ainda não publica este endpoint — a lista fica indisponível até a integração.";
    }
    if (e.status === 409) {
      return "Há um turno em andamento nesta sessão — interrompa o turno antes de limpar o contexto.";
    }
    if (e.status === 401) {
      return "Sessão expirada — faça login novamente.";
    }
    return `Erro ${e.status} ao falar com o worker.`;
  }
  return "Falha de rede ao falar com o worker.";
}
