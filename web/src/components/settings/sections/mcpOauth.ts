// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// OAuth authorization of a hosted MCP server, via browser popup.
//
// The popup must be opened INSIDE the click (otherwise the popup blocker stops it);
// so the caller opens `openOauthPopup()` first and only then calls `runOauth`.

import { api } from "../../../api";

export function openOauthPopup(): Window | null {
  return window.open("about:blank", "mcp-oauth", "width=520,height=720");
}

/** true = authorized; false = popup closed without finishing. Throws on server error. */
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
    // Popup closed by hand (or the return page closed itself): closes the cycle and lets the
    // list reload — the real state comes from /api/mcp/servers.
    const timer = window.setInterval(() => {
      if (popup && popup.closed) done(() => resolve(false));
    }, 500);
  });
}
