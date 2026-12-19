// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Global notifications channel (SSE `/api/notifications/events`): ONE connection
 * per tab, shared via context. Anyone who needs to react to an event uses
 * `useGlobalEvents(handler)` — the handler may be an inline arrow.
 *
 * The engine sends `event: <kind>` with `data = { session_id, ...payload }`
 * (routes/notifications.py). Kinds: user_request, user_request_auto,
 * user_request_cancelled, user_request_answered, calendar_alert, calendar_alarm, job_started,
 * job_done, voice_ack, settings_changed, browser_event, turn_started,
 * turn_settled, workflow_gate (`session_id` = `__workflows__`).
 */
import { createContext, useContext, useEffect, useRef, type ReactNode } from "react";
import { subscribeSse } from "../components/apps/http";

export interface GlobalEvent {
  kind: string;
  /** payload `session_id` (`__calendar__` for calendar alarms). */
  sessionId: string | null;
  data: Record<string, unknown>;
}

export type GlobalEventListener = (event: GlobalEvent) => void;
type Subscribe = (listener: GlobalEventListener) => () => void;

const GlobalEventsContext = createContext<Subscribe | null>(null);

export function GlobalEventsProvider({ children }: { children: ReactNode }) {
  const listeners = useRef(new Set<GlobalEventListener>());
  const subscribe = useRef<Subscribe>((listener) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  });

  useEffect(() => {
    const stop = subscribeSse("/api/notifications/events", (kind, data) => {
      const sid = typeof data.session_id === "string" ? data.session_id : null;
      const event: GlobalEvent = { kind, sessionId: sid, data };
      for (const fn of [...listeners.current]) {
        try {
          fn(event);
        } catch {
          /* a subscriber that throws does not take down the others */
        }
      }
    });
    return stop;
  }, []);

  return <GlobalEventsContext.Provider value={subscribe.current}>{children}</GlobalEventsContext.Provider>;
}

export function useGlobalEvents(handler: GlobalEventListener): void {
  const subscribe = useContext(GlobalEventsContext);
  if (!subscribe) throw new Error("useGlobalEvents fora de <GlobalEventsProvider>");
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => subscribe((e) => ref.current(e)), [subscribe]);
}
