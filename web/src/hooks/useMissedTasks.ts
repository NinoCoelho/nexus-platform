// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Missed scheduled tasks (the engine was down):
 * `GET /api/vault/calendar/events/missed` (routes/vault_calendar.py), checked
 * on load and when the tab becomes visible again. Dismissed ids are kept in
 * sessionStorage so the modal does not reopen in the same session.
 * Rerun: `POST /api/vault/calendar/events/{id}/fire?path=`.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";

export interface MissedEvent {
  id: string;
  title: string;
  start: string;
  path: string;
  calendar_title?: string;
  assignee?: string | null;
  occurrence_start?: string;
}

const KEY = "nxp-missed-dismissed";

function loadDismissed(): Set<string> {
  try {
    return new Set(JSON.parse(sessionStorage.getItem(KEY) ?? "[]") as string[]);
  } catch {
    return new Set();
  }
}

export function useMissedTasks() {
  const [missed, setMissed] = useState<MissedEvent[]>([]);
  const dismissed = useRef(loadDismissed());

  const refresh = useCallback(() => {
    api<{ events: MissedEvent[] }>("GET", "/api/vault/calendar/events/missed")
      .then((r) => setMissed((r.events ?? []).filter((e) => !dismissed.current.has(e.id))))
      .catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
    const onVisible = () => document.visibilityState === "visible" && refresh();
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [refresh]);

  const dismiss = useCallback((ids: string[]) => {
    ids.forEach((id) => dismissed.current.add(id));
    try {
      sessionStorage.setItem(KEY, JSON.stringify([...dismissed.current]));
    } catch {
      /* modo privado */
    }
    setMissed((prev) => prev.filter((e) => !ids.includes(e.id)));
  }, []);

  return { missed, dismiss };
}
