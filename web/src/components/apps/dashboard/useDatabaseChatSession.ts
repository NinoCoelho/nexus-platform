// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Single-session chat hook for the database chat bubble. The session id
 * is saved in `_data.md` (`chat_session_id`), so reloading the page
 * resumes the conversation. The first message of a new database creates the
 * session via /vault/dispatch (mode "chat-hidden") and feeds the agent the
 * database context in a seed message that doesn't show in the conversation.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../../api";
import { t, errorMessage, frameErrorMessage } from "../../../i18n";
import { fetchDashboard, putDashboard } from "../api/dashboard";
import { HIDDEN_SEED_MARKER, getSession, runChatTurn } from "./session";

export interface BubbleMessage {
  role: "user" | "assistant";
  content: string;
  hidden?: boolean;
  pending?: boolean;
}

export interface DatabaseChatSession {
  sessionId: string | null;
  messages: BubbleMessage[];
  thinking: boolean;
  send: (text: string) => Promise<void>;
  stop: () => void;
  error: string | null;
  /** True while the session is being created (first message). */
  bootstrapping: boolean;
}

interface DispatchResult {
  session_id: string;
  seed_message?: string;
}

export function useDatabaseChatSession(
  folder: string | null,
  options?: { onTurnComplete?: () => void },
): DatabaseChatSession {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<BubbleMessage[]>([]);
  const [thinking, setThinking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [bootstrapping, setBootstrapping] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const sidRef = useRef<string | null>(null);
  const folderRef = useRef(folder);
  folderRef.current = folder;
  const onTurnCompleteRef = useRef(options?.onTurnComplete);
  onTurnCompleteRef.current = options?.onTurnComplete;

  useEffect(() => {
    let cancelled = false;
    setMessages([]);
    setSessionId(null);
    sidRef.current = null;
    setError(null);
    setThinking(false);
    if (!folder) return;
    (async () => {
      try {
        const dash = await fetchDashboard(folder);
        if (cancelled || !dash.chat_session_id) return;
        setSessionId(dash.chat_session_id);
        sidRef.current = dash.chat_session_id;
        try {
          const detail = await getSession(dash.chat_session_id);
          if (cancelled) return;
          setMessages(
            detail.messages
              .filter((m) => m.role === "user" || m.role === "assistant")
              .map((m) => ({
                role: m.role as "user" | "assistant",
                content: m.content,
                hidden: m.content.startsWith(HIDDEN_SEED_MARKER.trim()),
              })),
          );
        } catch {
          /* history is optional; the session id remains valid */
        }
      } catch (e) {
        if (!cancelled) setError(errorMessage(e));
      }
    })();
    return () => {
      cancelled = true;
      abortRef.current?.abort();
    };
  }, [folder]);

  const patchLast = (fn: (last: BubbleMessage) => BubbleMessage) =>
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      if (!last || last.role !== "assistant" || !last.pending) return prev;
      return [...prev.slice(0, -1), fn(last)];
    });

  const send = useCallback(async (raw: string) => {
    const text = raw.trim();
    const folder_ = folderRef.current;
    if (!folder_ || !text) return;
    const ac = new AbortController();
    abortRef.current = ac;
    setThinking(true);
    setError(null);
    try {
      let sid = sidRef.current;
      if (!sid) {
        setBootstrapping(true);
        try {
          const dispatch = await api<DispatchResult>("POST", "/api/vault/dispatch", {
            folder: folder_,
            mode: "chat-hidden",
          });
          sid = dispatch.session_id;
          sidRef.current = sid;
          setSessionId(sid);
          void putDashboard(folder_, { chat_session_id: sid }).catch(() => {});
          if (dispatch.seed_message) {
            setMessages((prev) => [...prev, { role: "user", content: dispatch.seed_message!, hidden: true }]);
            // The reply to the seed is just context preparation — discarded.
            let failure: string | null = null;
            await runChatTurn(sid, dispatch.seed_message, (kind, d) => {
              if (kind === "error") failure = frameErrorMessage(d);
            }, ac.signal);
            if (failure) throw new Error(failure);
          }
        } finally {
          setBootstrapping(false);
        }
      }

      setMessages((prev) => [...prev, { role: "user", content: text }, { role: "assistant", content: "", pending: true }]);
      let acc = "";
      await runChatTurn(sid, text, (kind, d) => {
        if (kind === "delta" && typeof d.text === "string") {
          acc += d.text;
          patchLast((l) => ({ ...l, content: acc }));
        } else if (kind === "done") {
          patchLast(() => ({ role: "assistant", content: (d.reply as string) || acc }));
        } else if (kind === "error") {
          if (d.reason === "cancelled") {
            patchLast(() => ({ role: "assistant", content: acc }));
            return;
          }
          const detail = frameErrorMessage(d);
          setError(detail);
          patchLast(() => ({ role: "assistant", content: t("apps.chat.errorBubble", { detail }) }));
        }
      }, ac.signal);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError(errorMessage(e));
    } finally {
      // Empty reply (abort/error without text) leaves no pending bubble.
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        return last && last.role === "assistant" && last.pending ? prev.slice(0, -1).concat(last.content ? [{ ...last, pending: false }] : []) : prev;
      });
      setThinking(false);
      abortRef.current = null;
      try {
        onTurnCompleteRef.current?.();
      } catch {
        /* a listener error must not break the chat */
      }
    }
  }, []);

  const stop = useCallback(() => {
    const sid = sidRef.current;
    abortRef.current?.abort();
    if (sid) void api("POST", `/api/chat/${sid}/cancel`).catch(() => {});
  }, []);

  return { sessionId, messages, thinking, send, stop, error, bootstrapping };
}
