// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Autorização OAuth de um servidor MCP hospedado, via popup do navegador.
//
// O popup precisa ser aberto DENTRO do clique (senão o bloqueador de popups barra);
// por isso quem chama abre `openOauthPopup()` primeiro e só depois chama `runOauth`.

import { api } from "../../../api";

export function openOauthPopup(): Window | null {
  return window.open("about:blank", "mcp-oauth", "width=520,height=720");
}

/** true = autorizado; false = popup fechado sem concluir. Lança em erro do servidor. */
export async function runOauth(name: string, popup: Window | null): Promise<boolean> {
  let res: { authorization_url?: string; authorized?: boolean };
  try {
    res = await api("POST", `/api/mcp/oauth/${encodeURIComponent(name)}/start`, { redirect_base: window.location.origin });
  } catch (e) {
    popup?.close();
    throw e;
  }
  if (res.authorized || !res.authorization_url) {
    popup?.close();
    return true;
  }
  if (!popup) {
    window.open(res.authorization_url, "_blank");
  } else {
    popup.location.href = res.authorization_url;
  }
  return new Promise<boolean>((resolve, reject) => {
    const done = (fn: () => void) => {
      window.removeEventListener("message", onMsg);
      window.clearInterval(timer);
      fn();
    };
    const onMsg = (ev: MessageEvent) => {
      if (ev.origin !== window.location.origin || ev.data?.type !== "mcp-oauth") return;
      if (ev.data.ok) done(() => resolve(true));
      else done(() => reject(new Error(String(ev.data.error || "authorization failed"))));
    };
    window.addEventListener("message", onMsg);
    // Popup fechado à mão (ou a página de retorno se fechou): fecha o ciclo e deixa a
    // lista recarregar — o estado real vem de /api/mcp/servers.
    const timer = window.setInterval(() => {
      if (popup && popup.closed) done(() => resolve(false));
    }, 500);
  });
}
