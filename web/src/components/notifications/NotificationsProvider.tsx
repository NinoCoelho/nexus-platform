// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Shell notifications layer: a single SSE channel (GlobalEventsProvider) and
 * the derived state — bell history, running tasks, calendar
 * alarms and missed tasks — exposed via `useNotifications()`.
 */
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { GlobalEventsProvider, useGlobalEvents } from "../../hooks/useGlobalEvents";
import { useNotificationCenter } from "../../hooks/useNotificationCenter";
import { useRunningJobs } from "../../hooks/useRunningJobs";
import { useCalendarAlarms } from "../../hooks/useCalendarAlarms";
import { useMissedTasks } from "../../hooks/useMissedTasks";
import { notify } from "./notify";
import type { News } from "../collab/model";
import { refreshNotices } from "../collab/openChat";
import { t } from "../../i18n";
import { AlarmPopups } from "./AlarmPopups";
import { MissedTasksDialog } from "./MissedTasksDialog";
import { SessionPeekDialog } from "./SessionPeekDialog";
import "./notifications.css";

interface NotificationsValue {
  center: ReturnType<typeof useNotificationCenter>;
  jobs: ReturnType<typeof useRunningJobs>;
  alarms: ReturnType<typeof useCalendarAlarms>;
  missed: ReturnType<typeof useMissedTasks>;
  /** Opens a session in Chat (shell navigation). */
  openSession: (sessionId: string) => void;
  /** Popup for a session: its pending HITL (answerable) + read-only conversation. Works for bot-less (automatic) sessions. */
  peekSession: (sessionId: string, requestId?: string) => void;
  /** Collaboration lines for the bell, and where clicking one leads. */
  news: News[];
  openNews: (item: News) => void;
}

const Ctx = createContext<NotificationsValue | null>(null);

export function useNotifications(): NotificationsValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useNotifications fora de <NotificationsProvider>");
  return v;
}

type Props = {
  openSession: (sessionId: string) => void;
  news?: News[];
  openNews?: (item: News) => void;
  /** Session popup asked from outside (a link); consumed once. */
  peekRequest?: { sessionId: string; requestId?: string } | null;
  onPeekConsumed?: () => void;
  children: ReactNode;
};

function Inner({ openSession, news = [], openNews = () => undefined, peekRequest, onPeekConsumed, children }: Props) {
  const center = useNotificationCenter();
  const jobs = useRunningJobs();
  const alarms = useCalendarAlarms();
  const missed = useMissedTasks();
  const [peek, setPeek] = useState<{ sessionId: string; requestId?: string } | null>(null);
  const peekSession = useCallback((sessionId: string, requestId?: string) => setPeek({ sessionId, requestId }), []);
  useEffect(() => {
    if (!peekRequest) return;
    peekSession(peekRequest.sessionId, peekRequest.requestId);
    onPeekConsumed?.();
  }, [peekRequest, onPeekConsumed, peekSession]);
  useGlobalEvents((e) => {
    const d = e.data;
    if (e.kind === "chat_message") {
      // The gateway files the notice right after the message lands: look now and shortly after.
      refreshNotices();
      window.setTimeout(refreshNotices, 3000);
    }
    const sid = e.sessionId && !e.sessionId.startsWith("__") ? e.sessionId : null;
    const open = sid ? () => openSession(sid) : undefined;
    const openHitl = sid ? () => peekSession(sid, String(d.request_id ?? "") || undefined) : undefined;
    if (e.kind === "user_request") notify(t("notifications.desktop.needsYou"), String(d.prompt ?? ""), openHitl);
    else if (e.kind === "calendar_alarm") notify(String(d.title ?? t("notifications.alarm.default")), String(d.body ?? ""));
    else if (e.kind === "workflow_gate") notify(t("notifications.desktop.workflowGate"), `${String(d.workflow_name ?? "")}: ${String(d.prompt ?? "")}`.replace(/^: /, ""));
    else if (e.kind === "job_done") notify(t("notifications.desktop.jobDone"), String(d.title ?? d.type ?? ""), open);
  });
  return (
    <Ctx.Provider value={{ center, jobs, alarms, missed, openSession, peekSession, news, openNews }}>
      {children}
      <AlarmPopups />
      <MissedTasksDialog onOpenSession={openSession} />
      {peek && <SessionPeekDialog sessionId={peek.sessionId} requestId={peek.requestId} showConversation={!peek.requestId} onClose={() => setPeek(null)} onOpenChat={(id) => { setPeek(null); openSession(id); }} />}
    </Ctx.Provider>
  );
}

export function NotificationsProvider(props: Props) {
  return (
    <GlobalEventsProvider>
      <Inner {...props} />
    </GlobalEventsProvider>
  );
}
