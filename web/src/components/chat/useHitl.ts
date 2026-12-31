// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import { toast } from "../ui";
import { t } from "../../i18n";
import type { UserRequest } from "./chatUtils";

type Pending = UserRequest & { session_id?: string };

/**
 * Queue of `ask_user` requests for the open session. Requests arrive through the
 * /chat/{sid}/events channel (fed by `onEvent`); when opening the session we also
 * recover what was already pending (page reload): the live request
 * at /chat/{sid}/pending and the "parked" ones at /notifications/pending.
 */
export function useHitl(sid: string | null, onAnswered: () => void) {
  const [queue, setQueue] = useState<UserRequest[]>([]);
  const [minimized, setMinimized] = useState(false);
  const [answering, setAnswering] = useState(false);
  const answeredRef = useRef(onAnswered);
  answeredRef.current = onAnswered;

  // "Yes to all": when the automatic approval ends (ms epoch; 0 = off).
  const [grantUntil, setGrantUntil] = useState(0);

  // Requests already seen / already resolved in this session: `recover()` runs on every
  // open/reconnect and must not reopen a minimized dialog nor resurrect
  // an answered request (that was the popup "flicker").
  const seenRef = useRef<Set<string>>(new Set());
  const resolvedRef = useRef<Set<string>>(new Set());

  const add = useCallback((r: UserRequest) => {
    if (!r?.request_id || resolvedRef.current.has(r.request_id)) return;
    if (seenRef.current.has(r.request_id)) return;
    seenRef.current.add(r.request_id);
    setQueue((q) => (q.some((x) => x.request_id === r.request_id) ? q : [...q, r]));
    setMinimized(false);
  }, []);

  const drop = useCallback((requestId: string) => {
    resolvedRef.current.add(requestId);
    setQueue((q) => q.filter((x) => x.request_id !== requestId));
  }, []);

  // Note: /chat/{sid}/events and /chat/{sid}/pending are NOT filtered by
  // `suppress_web_prompt` on purpose (hitl_routing.py): in a Chrome side-panel
  // session opened on the web the prompt must be answerable here. The filter applies
  // only to the global channel and to /notifications/pending, which already come filtered.
  const sidRef = useRef(sid);
  sidRef.current = sid;
  /** Recovers pending items for the session (open and reconnect of the /events channel). */
  const recover = useCallback(async () => {
    const s = sidRef.current;
    if (!s) return;
    const stale = () => sidRef.current !== s;
    try {
      const live = await api<{ pending: UserRequest | null }>("GET", `/api/chat/${s}/pending`);
      if (!stale() && live.pending) add(live.pending);
    } catch { /* nothing recoverable pending */ }
    try {
      const all = await api<{ pending: Pending[] }>("GET", "/api/notifications/pending");
      if (stale()) return;
      for (const p of all.pending ?? []) if (p.session_id === s) add(p);
    } catch { /* idem */ }
  }, [add]);

  const refreshGrant = useCallback(async () => {
    const s = sidRef.current;
    if (!s) return;
    try {
      const g = await api<{ remaining_s: number }>("GET", `/api/chat/${s}/approval-grant`);
      if (sidRef.current === s) setGrantUntil(g.remaining_s > 0 ? Date.now() + g.remaining_s * 1000 : 0);
    } catch { /* the notice is optional */ }
  }, []);

  const revokeGrant = useCallback(async () => {
    if (!sidRef.current) return;
    try {
      await api("DELETE", `/api/chat/${sidRef.current}/approval-grant`);
      setGrantUntil(0);
    } catch {
      toast(t("chat.hitl.sendFailed"), "error");
    }
  }, []);

  // `load()` resets the sid (null) and sets it again — even when reloading the SAME session. Clearing
  // the queue in that pass dropped the open dialog (the confirmation popup "flicker").
  // The queue is only discarded when switching to ANOTHER session.
  const lastSidRef = useRef<string | null>(null);
  useEffect(() => {
    if (sid === null) return;
    if (lastSidRef.current !== sid) {
      setQueue([]);
      setMinimized(false);
      setGrantUntil(0);
      seenRef.current = new Set();
      resolvedRef.current = new Set();
    }
    lastSidRef.current = sid;
    void recover();
    void refreshGrant();
  }, [sid, recover, refreshGrant]);

  const onEvent = useCallback((kind: string, data: Record<string, unknown>) => {
    if (kind === "user_request") add(data as unknown as UserRequest);
    else if (kind === "user_request_cancelled" || kind === "user_request_answered") {
      // Answered on another surface (extension, iOS, push) or canceled: the card disappears.
      drop(String(data.request_id ?? ""));
      void refreshGrant();
    }
  }, [add, drop, refreshGrant]);

  const current = queue[0] ?? null;

  const inflightRef = useRef(false);
  const answer = useCallback(async (value: string | Record<string, unknown>) => {
    if (!sid || !current || inflightRef.current) return;
    inflightRef.current = true;
    const encoded = typeof value === "string" ? value : JSON.stringify(value);
    setAnswering(true);
    try {
      await api("POST", `/api/chat/${sid}/respond`, { request_id: current.request_id, answer: encoded });
      drop(current.request_id);
      answeredRef.current();
      void refreshGrant();
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) {
        toast(t("chat.hitl.expired"), "error");
        drop(current.request_id);
      } else {
        toast(t("chat.hitl.sendFailed"), "error");
      }
    } finally {
      inflightRef.current = false;
      setAnswering(false);
    }
  }, [sid, current, drop, refreshGrant]);

  /** Cancels the whole operation (drops the request and the turn waiting on it). */
  const cancel = useCallback(async () => {
    if (!sid || !current) return;
    setAnswering(true);
    try {
      await api("POST", `/api/chat/${sid}/hitl/${current.request_id}/cancel`);
    } catch { /* already resolved */ }
    drop(current.request_id);
    setAnswering(false);
  }, [sid, current, drop]);

  return { current, minimized, setMinimized, answering, answer, cancel, onEvent, recover, grantUntil, revokeGrant };
}
