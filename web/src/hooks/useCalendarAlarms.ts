// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Calendar alarms. `calendar_alarm` event from the global channel (published
 * em routes via app_lifespan `_calendar_notifier`; payload em
 * heartbeat_drivers/calendar_trigger/driver.py). On load, recovers those
 * already ringing via `GET /api/vault/calendar/alarms`. Acknowledge and snooze:
 * `POST /api/vault/calendar/events/{id}/alarm/ack|snooze`
 * (routes/vault_calendar.py).
 */
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { toast } from "../components/ui";
import { t } from "../i18n";
import { useGlobalEvents } from "./useGlobalEvents";

export interface ActiveAlarm {
  eventId: string;
  occurrenceStart: string;
  title: string;
  body: string;
  calendarTitle: string;
  path: string;
}

const same = (a: ActiveAlarm, b: ActiveAlarm) =>
  a.eventId === b.eventId && a.occurrenceStart === b.occurrenceStart;

export function useCalendarAlarms() {
  const [alarms, setAlarms] = useState<ActiveAlarm[]>([]);

  const add = useCallback((alarm: ActiveAlarm) => {
    setAlarms((prev) => (prev.some((a) => same(a, alarm)) ? prev : [...prev, alarm]));
  }, []);

  // Alarms already ringing when the tab opened (the list carries no title:
  // look it up in the source calendar).
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await api<{ alarms: { event_id: string; occurrence_start: string; calendar_path?: string | null }[] }>(
          "GET",
          "/api/vault/calendar/alarms",
        );
        for (const a of r.alarms ?? []) {
          let title = t("notifications.alarm.default");
          let body = "";
          let calendarTitle = "";
          const path = a.calendar_path ?? "";
          if (path) {
            try {
              const evs = await api<{ events: { id: string; title?: string; body?: string; calendar_title?: string }[] }>(
                "GET",
                `/api/vault/calendar/events?path=${encodeURIComponent(path)}`,
              );
              const ev = evs.events.find((x) => x.id === a.event_id);
              if (ev) {
                title = ev.title || title;
                body = ev.body ?? "";
                calendarTitle = ev.calendar_title ?? "";
              }
            } catch {
              /* no title — show the generic one */
            }
          }
          if (!cancelled) add({ eventId: a.event_id, occurrenceStart: a.occurrence_start, title, body, calendarTitle, path });
        }
      } catch {
        /* engine sem alarm store — nada tocando */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [add]);

  useGlobalEvents((e) => {
    if (e.kind !== "calendar_alarm") return;
    const d = e.data;
    add({
      eventId: String(d.event_id ?? ""),
      occurrenceStart: String(d.occurrence_start ?? d.start ?? ""),
      title: String(d.title ?? t("notifications.alarm.default")),
      body: String(d.body ?? ""),
      calendarTitle: String(d.calendar_title ?? ""),
      path: String(d.path ?? ""),
    });
  });

  const act = useCallback(async (alarm: ActiveAlarm, action: "ack" | "snooze", minutes = 5) => {
    try {
      await api(
        "POST",
        `/api/vault/calendar/events/${encodeURIComponent(alarm.eventId)}/alarm/${action}`,
        action === "snooze"
          ? { occurrence_start: alarm.occurrenceStart, minutes }
          : { occurrence_start: alarm.occurrenceStart },
      );
      setAlarms((prev) => prev.filter((a) => !same(a, alarm)));
      if (action === "snooze") toast(t("shell.calendar.snoozed", { minutes }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        // alarm already resolved (other tab/surface): just remove the card
        setAlarms((prev) => prev.filter((a) => !same(a, alarm)));
        return;
      }
      toast(t("shell.calendar.alarmFailed"), "error");
    }
  }, []);

  return {
    alarms,
    acknowledge: (a: ActiveAlarm) => act(a, "ack"),
    snooze: (a: ActiveAlarm, minutes: number) => act(a, "snooze", minutes),
  };
}
