// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Histórico do sino: `GET /api/notifications/history` (HITL persistido —
 * routes/notifications.py), atualizado a cada evento HITL do canal global.
 * "Não lidas" = pedidos ainda pendentes + linhas criadas depois da última
 * abertura do sino (marca guardada em localStorage).
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useGlobalEvents } from "./useGlobalEvents";

export type HitlStatus = "pending" | "answered" | "cancelled" | "timed_out" | "expired" | string;

export interface HitlRow {
  request_id: string;
  session_id: string;
  kind: string;
  prompt: string;
  choices?: string[] | null;
  status: HitlStatus;
  answer?: string | null;
  reason?: string | null;
  created_at: string;
  resolved_at?: string | null;
  session_title?: string | null;
  parked?: boolean;
}

const SEEN_KEY = "nxp-notif-seen";
const HITL_KINDS = new Set([
  "user_request", "user_request_auto", "user_request_cancelled", "user_request_answered",
]);

/** SQLite `CURRENT_TIMESTAMP` é UTC sem fuso ("YYYY-MM-DD HH:MM:SS"). */
export function parseDbTime(value: string | null | undefined): number {
  if (!value) return 0;
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value.replace(" ", "T")}Z`;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? 0 : t;
}

export function useNotificationCenter() {
  const [history, setHistory] = useState<HitlRow[]>([]);
  const [seenAt, setSeenAt] = useState(() => Number(localStorage.getItem(SEEN_KEY)) || 0);

  const refresh = useCallback(() => {
    api<{ history: HitlRow[] }>("GET", "/api/notifications/history?limit=50")
      .then((r) => setHistory(r.history ?? []))
      .catch(() => {});
  }, []);

  useEffect(refresh, [refresh]);
  useGlobalEvents((e) => {
    if (HITL_KINDS.has(e.kind)) refresh();
  });

  const markSeen = useCallback(() => {
    const now = Date.now();
    localStorage.setItem(SEEN_KEY, String(now));
    setSeenAt(now);
  }, []);

  const pendingCount = useMemo(() => history.filter((h) => h.status === "pending").length, [history]);
  const unreadCount = useMemo(
    () => history.filter((h) => h.status === "pending" || parseDbTime(h.created_at) > seenAt).length,
    [history, seenAt],
  );

  return { history, refresh, pendingCount, unreadCount, markSeen };
}
