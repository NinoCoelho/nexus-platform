import { AlarmClock } from "lucide-react";
import { Button } from "../Button";
import { useNotifications } from "./NotificationsProvider";

const SNOOZE_MIN = [5, 10, 30];

/** Alarmes do calendário tocando: ficam na tela até confirmar ou adiar. */
export function AlarmPopups() {
  const { alarms } = useNotifications();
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
              Dispensar
            </Button>
            {SNOOZE_MIN.map((m) => (
              <Button key={m} size="compact" onClick={() => void alarms.snooze(a, m)}>
                Adiar {m} min
              </Button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
