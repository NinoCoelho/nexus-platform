import { JobsIndicator } from "./JobsIndicator";
import { NotificationBell } from "./NotificationBell";

/** Itens do cabeçalho do shell: tarefas em execução + sino. */
export function NotificationsHeader() {
  return (
    <div className="nt-header">
      <JobsIndicator />
      <NotificationBell />
    </div>
  );
}
