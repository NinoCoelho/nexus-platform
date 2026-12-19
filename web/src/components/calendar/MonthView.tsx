// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useState } from "react";
import type { CalendarEvent } from "./api";
import { useT, fmtDate } from "../../i18n";
import { addDays, dowShort, fmtTime, isSameDay, occurrenceDate, startOfDay, toDateKey, viewWindow, weekDays } from "./dates";
import { DRAG_MIME, EventIcons, eventKey, isDraggable, startDrag } from "./EventChip";

interface Props {
  anchor: Date;
  events: CalendarEvent[];
  colorOf: (path: string | undefined) => string;
  onDayClick: (day: Date) => void;
  onEventClick: (ev: CalendarEvent) => void;
  onMove: (ev: { path: string; id: string }, day: Date) => void;
}

export default function MonthView({ anchor, events, colorOf, onDayClick, onEventClick, onMove }: Props) {
  const { t } = useT();
  const today = new Date();
  const [over, setOver] = useState<string | null>(null);
  const { from } = viewWindow("month", anchor);
  const days = Array.from({ length: 42 }, (_, i) => addDays(from, i));

  const byDay = new Map<string, CalendarEvent[]>();
  for (const ev of events) {
    const k = toDateKey(occurrenceDate(ev));
    byDay.set(k, [...(byDay.get(k) ?? []), ev]);
  }
  for (const list of byDay.values()) {
    list.sort((a, b) => occurrenceDate(a).getTime() - occurrenceDate(b).getTime());
  }

  return (
    <div className="calx-month" role="grid" aria-label={t("calendar.month.aria")}>
      {weekDays().map((d) => <div key={d.getDay()} className="calx-dow" role="columnheader">{dowShort(d)}</div>)}
      {days.map((day) => {
        const key = toDateKey(day);
        const list = byDay.get(key) ?? [];
        const other = day.getMonth() !== anchor.getMonth();
        const isToday = isSameDay(day, today);
        return (
          <div
            key={key}
            role="gridcell"
            tabIndex={0}
            aria-current={isToday ? "date" : undefined}
            aria-label={fmtDate(day, { weekday: "long", day: "numeric", month: "long" })}
            className={`calx-cell${other ? " other" : ""}${isToday ? " today" : ""}${over === key ? " drop" : ""}`}
            onClick={() => onDayClick(startOfDay(day))}
            onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onDayClick(startOfDay(day)); } }}
            onDragOver={(e) => { if (e.dataTransfer.types.includes(DRAG_MIME)) { e.preventDefault(); setOver(key); } }}
            onDragLeave={() => setOver((o) => (o === key ? null : o))}
            onDrop={(e) => {
              setOver(null);
              const raw = e.dataTransfer.getData(DRAG_MIME);
              if (raw) { e.preventDefault(); onMove(JSON.parse(raw), startOfDay(day)); }
            }}
          >
            <span className="calx-daynum">{day.getDate()}</span>
            {list.slice(0, 3).map((ev) => (
              <button
                key={eventKey(ev)}
                type="button"
                className={`calx-chip st-${ev.status}`}
                style={{ ["--cal-color" as string]: colorOf(ev.path) }}
                draggable={isDraggable(ev)}
                onDragStart={(e) => startDrag(e, ev)}
                onClick={(e) => { e.stopPropagation(); onEventClick(ev); }}
                title={ev.title}
              >
                {!ev.all_day && <span className="calx-chip-time">{fmtTime(occurrenceDate(ev))}</span>}
                <span className="calx-chip-title">{ev.title}</span>
                <EventIcons ev={ev} />
              </button>
            ))}
            {list.length > 3 && <span className="calx-more">{t("calendar.month.more", { n: list.length - 3 })}</span>}
          </div>
        );
      })}
    </div>
  );
}
