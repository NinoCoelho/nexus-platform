// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { DragEvent } from "react";
import { Bell, Repeat, Zap } from "lucide-react";
import { useT } from "../../i18n";
import type { CalendarEvent } from "./api";

export const DRAG_MIME = "application/x-nexus-calendar-event";

export function eventKey(ev: CalendarEvent): string {
  return `${ev.path}::${ev.id}::${ev.occurrence_start ?? ""}`;
}

export function startDrag(e: DragEvent, ev: CalendarEvent) {
  e.dataTransfer.setData(DRAG_MIME, JSON.stringify({ path: ev.path, id: ev.id }));
  e.dataTransfer.effectAllowed = "move";
}

/** Marcadores: agente, alarme do usuário, recorrência. */
export function EventIcons({ ev }: { ev: CalendarEvent }) {
  const { t } = useT();
  return (
    <>
      {ev.assignee?.includes("agent") && <Zap size={11} aria-label={t("calendar.marker.agent")} />}
      {ev.assignee?.includes("user") && <Bell size={11} aria-label={t("calendar.marker.alarm")} />}
      {ev.rrule && <Repeat size={11} aria-label={t("calendar.marker.recurring")} />}
    </>
  );
}

/** Eventos recorrentes não são arrastáveis: mover mexeria na série inteira. */
export const isDraggable = (ev: CalendarEvent) => !ev.rrule;
