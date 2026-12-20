// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Cliente da API do gateway — token JWT em localStorage, SSE por fetch. */

import type { QuotaSnapshot, UserRow } from "./types";

const TOKEN_KEY = "nxp_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, body: unknown) {
    super(`HTTP ${status}`);
    this.status = status;
    this.body = body;
  }
}

async function handle(resp: Response): Promise<unknown> {
  if (resp.status === 204) return null;
  const text = await resp.text();
  let body: unknown = text;
  try {
    body = JSON.parse(text);
  } catch {
    /* texto cru */
  }
  if (!resp.ok) throw new ApiError(resp.status, body);
  return body;
}

export async function api<T = unknown>(
  method: string,
  path: string,
  payload?: unknown,
): Promise<T> {
  const token = getToken();
  const resp = await fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  return handle(resp) as Promise<T>;
}

/** Bytes of a vault file (GET /api/vault/raw) — raw requires a Bearer,
 * so <img>/<iframe> get an object URL instead of the direct URL. The
 * caller revokes the URL. */
export async function fetchVaultBlob(path: string, sessionId?: string | null): Promise<Blob> {
  const token = getToken();
  const qs = `path=${encodeURIComponent(path)}${sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : ""}`;
  const resp = await fetch(`/api/vault/raw?${qs}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/** File uploaded to the user's vault (POST /api/vault/upload). */
export type UploadedFile = { path: string; size: number };

/** Multipart upload to the vault — XHR (fetch does not report upload
 * progress). No explicit Content-Type: the browser builds the boundary. Errors
 * become ApiError as in the rest of the client. */
export function uploadToVault(
  files: File[],
  folder = "uploads",
  onProgress?: (fraction: number) => void,
): Promise<UploadedFile[]> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const f of files) form.append("files", f, f.name);
    form.append("path", folder);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/vault/upload");
    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total);
    };
    xhr.onerror = () => reject(new ApiError(0, "network error"));
    xhr.onload = () => {
      let body: unknown = xhr.responseText;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* texto cru */
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new ApiError(xhr.status, body));
        return;
      }
      const uploaded = (body as { uploaded?: UploadedFile[] })?.uploaded ?? [];
      resolve(uploaded);
    };
    xhr.send(form);
  });
}

/** Authenticated SSE via fetch — EventSource does not send Authorization. */
export async function* sseStream(
  method: string,
  path: string,
  payload?: unknown,
  signal?: AbortSignal,
  onOpen?: () => void,
): AsyncGenerator<{ event?: string; data: string }> {
  const token = getToken();
  const resp = await fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: payload === undefined ? undefined : JSON.stringify(payload),
    signal,
  });
  if (!resp.ok || !resp.body) {
    throw new ApiError(resp.status, await resp.text().catch(() => ""));
  }
  try { onOpen?.(); } catch { /* a throwing callback does not bring down the stream */ }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      // CRLF → LF no buffer acumulado (um proxy pode reescrever as quebras de linha).
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
      let sep = buffer.indexOf("\n\n");
      while (sep !== -1) {
        const block = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        sep = buffer.indexOf("\n\n");
        const lines = block.split("\n");
        let event: string | undefined;
        const data: string[] = [];
        let framed = false;
        for (const line of lines) {
          // ": ping" and any other line starting with ":" is an SSE comment
          // (keepalive) — never data. Treating it as data broke the chat turn.
          if (line.startsWith(":")) continue;
          if (line.startsWith("event:")) { event = line.slice(6).trim(); framed = true; }
          else if (line.startsWith("data:")) { data.push(line.slice(5).trim()); framed = true; }
        }
        // Bare-JSON guard lines (no SSE prefix) are still delivered; comment-only
        // blocks are dropped.
        const bare = framed ? "" : lines.filter((l) => !l.startsWith(":")).join("\n").trim();
        const raw = data.join("\n") || bare;
        if (raw && raw !== "KEEPALIVE") {
          try {
            const obj = JSON.parse(raw) as Record<string, unknown>;
            // The `event:` header wins. `obj.kind` only applies to frames without a header: in
            // `user_request` the body carries `kind: "confirm"|"choice"|…` (dialog type) and,
            // with the precedence inverted, the event became "confirm" and the live request
            // was dropped (the dialog only showed up on reload, via /pending).
            yield { event: event ?? (obj.kind as string | undefined), data: raw };
          } catch {
            yield { event, data: raw };
          }
        }
      }
    }
  } finally {
    // Early return/throw of the consumer (or abort): release the connection.
    await reader.cancel().catch(() => {});
  }
}

/* ── Admin: user→group association and rework surfaces ───────────────────── */

/** Associates the user with a group (PUT /admin/users/{id}) — the only way to change
 * ceiling/skills; the new group's ceiling applies immediately downward. */
export function putUserGroup(userId: string, groupId: string): Promise<UserRow> {
  return api<UserRow>("PUT", `/admin/users/${userId}`, { group_id: groupId });
}

/** Quota snapshot for a user (admin) — "remaining quota" in the dialog. */
export function adminUserQuota(userId: string): Promise<QuotaSnapshot> {
  return api<QuotaSnapshot>("GET", `/admin/users/${userId}/quota`);
}

/** Revokes all of the user's active sessions (admin action). */
export function revokeUserSessions(userId: string): Promise<{ revoked: number }> {
  return api<{ revoked: number }>("POST", `/admin/users/${userId}/revoke-sessions`);
}
