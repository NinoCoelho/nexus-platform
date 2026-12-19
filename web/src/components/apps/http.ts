// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Bridge between the API clients ported from the original nexus and the gateway.
 *
 * The modules in `./api/*` were copied from the original nexus almost
 * unchanged: there they called `fetch(`${BASE}/…`)` straight on the engine, with no
 * authentication. Here the same engine sits behind the gateway (`/api/{path}` →
 * user worker) and every call needs the login Bearer. So each
 * module imports `appFetch as fetch` from here: the ported code does not change and all
 * calls go out authenticated.
 *
 * `EventSource` does not send the Authorization header, so SSE channels use
 * `subscribeSse`, which reads the stream via fetch (`sseStream` from `../../api`).
 */
import { ApiError, getToken, sseStream } from "../../api";
import { errorMessage } from "../../i18n";

/** Prefix of the engine routes on the gateway. Never ends with a slash. */
export const BASE = "/api";

/** `fetch` with the logged-in user's Bearer. Same signature as the global. */
export function appFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const token = getToken();
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
  if (token && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${token}`);
  return fetch(input, { ...(init ?? {}), headers });
}

/** Readable error from a non-ok HTTP response: gateway `code` → translated `err.<code>`;
 * without `code`/`detail` uses `fallback` (if given) or the generic `errorMessage`. */
export async function httpError(res: Response, fallback?: string): Promise<Error> {
  const body: unknown = await res.json().catch(() => ({}));
  const b = (body && typeof body === "object" ? body : {}) as { code?: unknown; detail?: unknown };
  if (fallback && !b.code && typeof b.detail !== "string") return new Error(fallback);
  return new Error(errorMessage(new ApiError(res.status, body)));
}

export type SseHandler = (kind: string, data: Record<string, unknown>) => void;

/**
 * Subscribes to an authenticated GET SSE channel. Reconnects with backoff (1s → 15s) if the
 * connection drops (backoff resets to 1s when the connection stayed open >5s, even
 * without frames); stops for good when the returned function is called. `onReconnect` runs on
 * each new attempt after a drop, so the caller can recover whatever
 * it may have missed in the meantime. `onOpen` runs once per established
 * connection (including the 1st): the channel has no replay, so the subscriber
 * recovers here what was published before the subscription existed.
 *
 * `kind` comes from the frame's `event:` or, failing that, from `data.kind`/`data.type`.
 */
export function subscribeSse(
  path: string,
  onEvent: SseHandler,
  onReconnect?: () => void,
  onOpen?: () => void,
): () => void {
  let stopped = false;
  let ctrl: AbortController | null = null;
  let delay = 1000;
  let reconnecting = false;

  const loop = async () => {
    while (!stopped) {
      ctrl = new AbortController();
      if (reconnecting) {
        try { onReconnect?.(); } catch { /* a throwing callback does not bring down the channel */ }
      }
      const openedAt = Date.now();
      try {
        for await (const frame of sseStream("GET", path, undefined, ctrl.signal, onOpen)) {
          delay = 1000;
          let data: Record<string, unknown>;
          try {
            data = JSON.parse(frame.data) as Record<string, unknown>;
          } catch {
            continue;
          }
          const kind = frame.event ?? (data.kind as string | undefined) ?? (data.type as string | undefined) ?? "message";
          try {
            onEvent(kind, data);
          } catch {
            /* a throwing listener does not bring down the channel */
          }
        }
      } catch {
        /* connection dropped or was aborted */
      }
      if (stopped) break;
      if (Date.now() - openedAt > 5000) delay = 1000;
      reconnecting = true;
      await new Promise((r) => setTimeout(r, delay));
      delay = Math.min(delay * 2, 15000);
    }
  };
  void loop();

  return () => {
    stopped = true;
    ctrl?.abort();
  };
}
