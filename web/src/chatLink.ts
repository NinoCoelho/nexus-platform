// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Links to a conversation: `<origin>/#/chat/<session>`. `?request=<id>` points at a pending
 *  question and `?peek=1` at a background run: both open the session popup, because those
 *  sessions may belong to no bot. The link carries no access: the sessions API still decides. */

const PREFIX = "#/chat/";
const KEY = "nxp-chat-link";

export type ChatLink = { sessionId: string; requestId?: string; peek: boolean };

export function chatLinkFromHash(hash: string): ChatLink | null {
  if (!hash.startsWith(PREFIX)) return null;
  const [path, query = ""] = hash.slice(PREFIX.length).split("?", 2);
  let sessionId: string;
  try {
    sessionId = decodeURIComponent(path);
  } catch {
    return null; // truncated or hand-edited %xx
  }
  // The id goes into API paths: nothing that could climb out of them.
  if (!/^[\w.:-]+$/.test(sessionId) || sessionId.startsWith("__") || /^\.+$/.test(sessionId)) return null;
  const params = new URLSearchParams(query);
  const requestId = params.get("request") || undefined;
  return { sessionId, requestId, peek: !!requestId || params.get("peek") === "1" };
}

/** Keeps the target across the sign-in redirects (the identity provider drops the hash). */
export function stashChatLink(): void {
  if (!chatLinkFromHash(window.location.hash)) return;
  sessionStorage.setItem(KEY, window.location.hash);
  window.history.replaceState({}, "", window.location.pathname + window.location.search);
}

export function takeChatLink(): ChatLink | null {
  const hash = sessionStorage.getItem(KEY);
  sessionStorage.removeItem(KEY);
  return hash ? chatLinkFromHash(hash) : null;
}
