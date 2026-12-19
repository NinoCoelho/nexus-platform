// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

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
