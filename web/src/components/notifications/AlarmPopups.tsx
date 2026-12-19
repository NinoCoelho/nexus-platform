// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { AlarmClock } from "lucide-react";
import { Button } from "../Button";
import { useT } from "../../i18n";
import { useNotifications } from "./NotificationsProvider";

const SNOOZE_MIN = [5, 10, 30];

/** Alarmes do calendário tocando: ficam na tela até confirmar ou adiar. */
export function AlarmPopups() {
  const { alarms } = useNotifications();
  const { t } = useT();
  if (alarms.alarms.length === 0) return null;
  return (
    <div className="nt-alarms" role="alert" aria-live="assertive">
      {alarms.alarms.map((a) => (
        <div className="nt-alarm" key={`${a.eventId}|${a.occurrenceStart}`}>
          <div className="nt-alarm-head">
            <AlarmClock size={16} />
            <strong>{a.title}</strong>
          </div>
          {a.calendarTitle && <div className="nt-time">{a.calendarTitle}</div>}
          {a.body && <p className="nt-alarm-body">{a.body}</p>}
          <div className="nt-alarm-actions">
            <Button variant="primary" size="compact" onClick={() => void alarms.acknowledge(a)}>
              {t("notifications.alarm.dismiss")}
            </Button>
            {SNOOZE_MIN.map((m) => (
              <Button key={m} size="compact" onClick={() => void alarms.snooze(a, m)}>
                {t("notifications.alarm.snooze", { n: m })}
              </Button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
