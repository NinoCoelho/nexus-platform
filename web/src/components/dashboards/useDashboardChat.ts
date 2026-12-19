// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Chat embedded in the dashboard editor: one session per dashboard (id kept in
 * localStorage). The id is generated on the client — `/api/chat/stream` creates the session if it does
 * not exist — and the 1st message carries the dashboard context (id, slug, tool to use).
 * Same transport as Apps (`runChatTurn`); the editor reloads at the end of each turn
 * and (throttled) on each tool result.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, frameErrorMessage } from "../../i18n";
import { HIDDEN_SEED_MARKER, getSession, runChatTurn } from "../apps/dashboard/session";
import { chatContext, type DashboardDoc } from "./editorModel";

export interface ChatMsg { role: "user" | "assistant"; content: string; pending?: boolean }

const key = (id: string) => `nxp-dash-chat-${id}`;
const TOOL_RELOAD_MS = 1500;

function load(id: string): string | null {
  try { return localStorage.getItem(key(id)); } catch { return null; }
}

export function useDashboardChat(doc: Pick<DashboardDoc, "id" | "slug" | "title"> | null, onChanged: () => void) {
  const id = doc?.id ?? null;
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [thinking, setThinking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sidRef = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const docRef = useRef(doc);
  docRef.current = doc;
  const changedRef = useRef(onChanged);
  changedRef.current = onChanged;

  useEffect(() => {
    sidRef.current = null;
    setSessionId(null);
    setMessages([]);
    setError(null);
    setThinking(false);
    if (!id) return;
    const sid = load(id);
    if (!sid) return;
    sidRef.current = sid;
    setSessionId(sid);
    let cancelled = false;
    getSession(sid)
      .then((d) => {
        if (cancelled) return;
        setMessages(
          d.messages
            .filter((m) => (m.role === "user" || m.role === "assistant") && m.content && !m.content.startsWith(HIDDEN_SEED_MARKER.trim()))
            .map((m) => ({ role: m.role as "user" | "assistant", content: m.content.replace(/^\[Contexto: [^\]]*\]\s*/, "") })),
        );
      })
      .catch(() => { /* expired session: starts over on the next message */ });
    return () => { cancelled = true; abortRef.current?.abort(); };
  }, [id]);

  const send = useCallback(async (raw: string) => {
    const text = raw.trim();
    const d = docRef.current;
    if (!text || !d) return;
    const ac = new AbortController();
    abortRef.current = ac;
    setThinking(true);
    setError(null);
    let first = false;
    if (!sidRef.current) {
      first = true;
      const sid = crypto.randomUUID();
      sidRef.current = sid;
      setSessionId(sid);
      try { localStorage.setItem(key(d.id), sid); } catch { /* sem storage */ }
    }
    const sid = sidRef.current;
    setMessages((p) => [...p, { role: "user", content: text }, { role: "assistant", content: "", pending: true }]);
    const patchLast = (fn: (l: ChatMsg) => ChatMsg) =>
      setMessages((p) => (p.length && p[p.length - 1].pending ? [...p.slice(0, -1), fn(p[p.length - 1])] : p));
    let acc = "";
    let lastReload = 0;
    try {
      await runChatTurn(sid, first ? `${chatContext(d)}\n\n${text}` : text, (kind, data) => {
        if (kind === "delta" && typeof data.text === "string") {
          acc += data.text;
          patchLast((l) => ({ ...l, content: acc }));
        } else if (kind === "done") {
          patchLast(() => ({ role: "assistant", content: (data.reply as string) || acc }));
        } else if (kind === "tool" || kind === "tool_result") {
          const now = Date.now();
          if (now - lastReload > TOOL_RELOAD_MS) { lastReload = now; changedRef.current(); }
        } else if (kind === "error") {
          if (data.reason === "cancelled") return;
          const detail = frameErrorMessage(data);
          setError(detail);
          patchLast(() => ({ role: "assistant", content: acc }));
        }
      }, ac.signal);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError(errorMessage(e));
    } finally {
      setMessages((p) => {
        const last = p[p.length - 1];
        return last?.pending ? p.slice(0, -1).concat(last.content ? [{ ...last, pending: false }] : []) : p;
      });
      setThinking(false);
      abortRef.current = null;
      try { changedRef.current(); } catch { /* a listener does not take down the chat */ }
    }
  }, []);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    const sid = sidRef.current;
    if (sid) void api("POST", `/api/chat/${sid}/cancel`).catch(() => {});
  }, []);

  return { sessionId, messages, thinking, error, send, stop };
}
