// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Session routes client — overview + actions (archive / clear-context).
//
// Types are local to this module (types.ts belongs to another agent). The paths
// follow what exists today in core/src/nexus/server/routes/sessions.py,
// proxied by the gateway at /api/{path} (server/src/nexus_platform_server/proxy.py):
//   GET  /api/sessions/overview?limit=N        → { sessions: [...] }  (to be implemented in the backend)
//   PATCH /api/sessions/{sid}/archive          → 204, body {"archived": bool}
//   POST  /api/sessions/archive-bulk          → {"archived": n}, body {"session_ids": [...]}
//   POST  /api/sessions/{sid}/clear-context   → {"session_id" (new), "archived" (old), "rotated", "summarized"}

import { api, ApiError } from "./api";
import { t } from "./i18n";

/** A session in the overview — contract pinned with the backend (GET /api/sessions/overview). */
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

/** Fetches the sessions overview. 404 = backend doesn't publish the endpoint yet. */
export async function fetchSessionsOverview(limit = 200): Promise<SessionOverview[]> {
  const data = await api<{ sessions?: SessionOverview[] }>(
    "GET",
    `/api/sessions/overview?limit=${limit}`,
  );
  return Array.isArray(data.sessions) ? data.sessions : [];
}

/** Archives or restores a session (PATCH — soft-hide, restorable). */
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
 * Clears the context: archives the current conversation and creates a successor thread with
 * the session memory. 409 when a turn is in progress in the session.
 */
export async function clearSessionContext(sessionId: string): Promise<ClearContextResult> {
  return api<ClearContextResult>(
    "POST",
    `/api/sessions/${encodeURIComponent(sessionId)}/clear-context`,
  );
}

/** Readable message for a banner — 404 has its own text (future endpoint). */
export function describeSessionError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404) {
      return t("sessions.err.404");
    }
    if (e.status === 409) {
      return t("sessions.err.409");
    }
    if (e.status === 401) {
      return t("sessions.err.401");
    }
    return t("sessions.err.status", { status: e.status });
  }
  return t("sessions.err.network");
}
