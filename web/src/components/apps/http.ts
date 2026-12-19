// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Ponte entre os clientes de API portados do nexus original e o gateway.
 *
 * Os módulos em `./api/*` foram copiados do nexus original quase sem
 * mudanças: lá eles chamavam `fetch(`${BASE}/…`)` direto no engine, sem
 * autenticação. Aqui o mesmo engine fica atrás do gateway (`/api/{path}` →
 * worker do usuário) e toda chamada precisa do Bearer do login. Por isso cada
 * módulo importa `appFetch as fetch` daqui: o código portado não muda e todas
 * as chamadas saem autenticadas.
 *
 * `EventSource` não manda o header Authorization, então os canais SSE usam
 * `subscribeSse`, que lê o stream via fetch (`sseStream` de `../../api`).
 */
import { ApiError, getToken, sseStream } from "../../api";
import { errorMessage } from "../../i18n";

/** Prefixo das rotas do engine no gateway. Nunca termina com barra. */
export const BASE = "/api";

/** `fetch` com o Bearer do usuário logado. Mesma assinatura do global. */
export function appFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const token = getToken();
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
  if (token && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${token}`);
  return fetch(input, { ...(init ?? {}), headers });
}

/** Erro legível de uma resposta HTTP não-ok: `code` do gateway → `err.<code>` traduzido;
 * sem `code`/`detail` usa `fallback` (se dado) ou o genérico de `errorMessage`. */
export async function httpError(res: Response, fallback?: string): Promise<Error> {
  const body: unknown = await res.json().catch(() => ({}));
  const b = (body && typeof body === "object" ? body : {}) as { code?: unknown; detail?: unknown };
  if (fallback && !b.code && typeof b.detail !== "string") return new Error(fallback);
  return new Error(errorMessage(new ApiError(res.status, body)));
}

export type SseHandler = (kind: string, data: Record<string, unknown>) => void;

/**
 * Assina um canal SSE GET autenticado. Reconecta com backoff (1s → 15s) se a
 * conexão cair (o backoff volta a 1s quando a conexão ficou aberta >5s, mesmo
 * sem frames); para de vez ao chamar a função devolvida. `onReconnect` roda a
 * cada nova tentativa depois de uma queda, para o chamador recuperar o que
 * possa ter perdido no intervalo. `onOpen` roda uma vez a cada conexão
 * estabelecida (inclusive a 1ª): o canal não tem replay, então quem assina
 * recupera aqui o que foi publicado antes da assinatura existir.
 *
 * `kind` vem do `event:` do frame ou, na falta dele, de `data.kind`/`data.type`.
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
        try { onReconnect?.(); } catch { /* callback com erro não derruba o canal */ }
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
            /* um listener com erro não derruba o canal */
          }
        }
      } catch {
        /* conexão caiu ou foi abortada */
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
