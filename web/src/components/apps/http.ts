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
import { getToken, sseStream } from "../../api";

/** Prefixo das rotas do engine no gateway. Nunca termina com barra. */
export const BASE = "/api";

/** `fetch` com o Bearer do usuário logado. Mesma assinatura do global. */
export function appFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const token = getToken();
  const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
  if (token && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${token}`);
  return fetch(input, { ...(init ?? {}), headers });
}

export type SseHandler = (kind: string, data: Record<string, unknown>) => void;

/**
 * Assina um canal SSE GET autenticado. Reconecta com backoff (1s → 15s) se a
 * conexão cair; para de vez ao chamar a função devolvida.
 *
 * `kind` vem do `event:` do frame ou, na falta dele, de `data.kind`/`data.type`.
 */
export function subscribeSse(path: string, onEvent: SseHandler): () => void {
  let stopped = false;
  let ctrl: AbortController | null = null;
  let delay = 1000;

  const loop = async () => {
    while (!stopped) {
      ctrl = new AbortController();
      try {
        for await (const frame of sseStream("GET", path, undefined, ctrl.signal)) {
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
