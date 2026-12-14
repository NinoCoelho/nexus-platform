/**
 * Camada de notificações do shell: um único canal SSE (GlobalEventsProvider) e
 * o estado derivado — histórico do sino, tarefas em execução, alarmes do
 * calendário e tarefas perdidas — exposto via `useNotifications()`.
 */
import { createContext, useContext, type ReactNode } from "react";
import { GlobalEventsProvider } from "../../hooks/useGlobalEvents";
import { useNotificationCenter } from "../../hooks/useNotificationCenter";
import { useRunningJobs } from "../../hooks/useRunningJobs";
import { useCalendarAlarms } from "../../hooks/useCalendarAlarms";
import { useMissedTasks } from "../../hooks/useMissedTasks";
import { AlarmPopups } from "./AlarmPopups";
import { MissedTasksDialog } from "./MissedTasksDialog";
import "./notifications.css";

interface NotificationsValue {
  center: ReturnType<typeof useNotificationCenter>;
  jobs: ReturnType<typeof useRunningJobs>;
  alarms: ReturnType<typeof useCalendarAlarms>;
  missed: ReturnType<typeof useMissedTasks>;
  /** Abre uma sessão no Chat (navegação do shell). */
  openSession: (sessionId: string) => void;
}

const Ctx = createContext<NotificationsValue | null>(null);

export function useNotifications(): NotificationsValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useNotifications fora de <NotificationsProvider>");
  return v;
}

function Inner({ openSession, children }: { openSession: (id: string) => void; children: ReactNode }) {
  const center = useNotificationCenter();
  const jobs = useRunningJobs();
  const alarms = useCalendarAlarms();
  const missed = useMissedTasks();
  return (
    <Ctx.Provider value={{ center, jobs, alarms, missed, openSession }}>
      {children}
      <AlarmPopups />
      <MissedTasksDialog onOpenSession={openSession} />
    </Ctx.Provider>
  );
}

export function NotificationsProvider({
  openSession,
  children,
}: {
  openSession: (sessionId: string) => void;
  children: ReactNode;
}) {
  return (
    <GlobalEventsProvider>
      <Inner openSession={openSession}>{children}</Inner>
    </GlobalEventsProvider>
  );
}
