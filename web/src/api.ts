/** Cliente da API do gateway — token JWT em localStorage, SSE por fetch. */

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

/** SSE autenticado via fetch — EventSource não envia Authorization. */
export async function* sseStream(
  method: string,
  path: string,
  payload?: unknown,
  signal?: AbortSignal,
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
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep = buffer.indexOf("\n\n");
    while (sep !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      sep = buffer.indexOf("\n\n");
      const lines = block.split("\n");
      let event: string | undefined;
      const data: string[] = [];
      for (const line of lines) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trim());
      }
      const raw = data.join("\n") || block;
      if (raw && raw !== "KEEPALIVE") {
        try {
          const obj = JSON.parse(raw) as Record<string, unknown>;
          yield { event: (obj.kind as string) ?? event, data: raw };
        } catch {
          yield { event, data: raw };
        }
      }
    }
  }
}
