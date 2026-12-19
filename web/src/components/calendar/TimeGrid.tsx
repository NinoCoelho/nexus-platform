// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import type { CalendarEvent } from "./api";
import { useT } from "../../i18n";
import { addDays, dowShort, fmtTime, isSameDay, occurrenceDate, parseEventDate, startOfDay, viewWindow, type ViewMode } from "./dates";
import { DRAG_MIME, EventIcons, eventKey, isDraggable, startDrag } from "./EventChip";

const HOUR_PX = 44;
const SNAP_MIN = 15;

interface Props {
  mode: Exclude<ViewMode, "month">;
  anchor: Date;
  events: CalendarEvent[];
  colorOf: (path: string | undefined) => string;
  onSlotClick: (when: Date) => void;
  onEventClick: (ev: CalendarEvent) => void;
  onMove: (ev: { path: string; id: string }, when: Date) => void;
}

interface Placed { ev: CalendarEvent; startMin: number; endMin: number; col: number; cols: number }

/** Eventos sobrepostos dividem a largura da coluna. */
function layout(items: { ev: CalendarEvent; startMin: number; endMin: number }[]): Placed[] {
  const sorted = [...items].sort((a, b) => a.startMin - b.startMin || a.endMin - b.endMin);
  const out: Placed[] = [];
  let cluster: { it: (typeof sorted)[number]; col: number }[] = [];
  let clusterEnd = -1;
  const flush = () => {
    const cols = Math.max(0, ...cluster.map((c) => c.col)) + 1;
    for (const c of cluster) out.push({ ...c.it, col: c.col, cols });
    cluster = [];
    clusterEnd = -1;
  };
  for (const it of sorted) {
    if (cluster.length && it.startMin >= clusterEnd) flush();
    const used = new Set(cluster.filter((c) => c.it.endMin > it.startMin).map((c) => c.col));
    let col = 0;
    while (used.has(col)) col++;
    cluster.push({ it, col });
    clusterEnd = Math.max(clusterEnd, it.endMin);
  }
  flush();
  return out;
}

/** Minutes since 00:00 from the pointer's vertical position in the column. */
function minutesAt(e: { clientY: number }, el: HTMLElement): number {
  const y = e.clientY - el.getBoundingClientRect().top;
  const m = Math.floor(((y / HOUR_PX) * 60) / SNAP_MIN) * SNAP_MIN;
  return Math.max(0, Math.min(24 * 60 - SNAP_MIN, m));
}

function at(day: Date, minutes: number): Date {
  const d = startOfDay(day);
  d.setMinutes(minutes);
  return d;
}

export default function TimeGrid({ mode, anchor, events, colorOf, onSlotClick, onEventClick, onMove }: Props) {
  const { t } = useT();
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(timer);
  }, []);
  const { from } = viewWindow(mode, anchor);
  const days = Array.from({ length: mode === "week" ? 7 : 1 }, (_, i) => addDays(from, i));

  return (
    <div className="calx-time" style={{ ["--cols" as string]: days.length }}>
      <div className="calx-time-head">
        <div className="calx-gutter" />
        {days.map((d) => (
          <div key={d.toISOString()} className={`calx-colhead${isSameDay(d, now) ? " today" : ""}`}>
            <span>{dowShort(d)}</span>
            <strong>{d.getDate()}</strong>
          </div>
        ))}
      </div>
      <div className="calx-time-allday">
        <div className="calx-gutter">{t("calendar.grid.allDay")}</div>
        {days.map((d) => {
          const list = events.filter((ev) => ev.all_day && isSameDay(occurrenceDate(ev), d));
          return (
            <div key={d.toISOString()} className="calx-allday-col">
              {list.map((ev) => (
                <button
                  key={eventKey(ev)}
                  type="button"
                  className={`calx-chip st-${ev.status}`}
                  style={{ ["--cal-color" as string]: colorOf(ev.path) }}
                  draggable={isDraggable(ev)}
                  onDragStart={(e) => startDrag(e, ev)}
                  onClick={() => onEventClick(ev)}
                  title={ev.title}
                >
                  <span className="calx-chip-title">{ev.title}</span>
                  <EventIcons ev={ev} />
                </button>
              ))}
            </div>
          );
        })}
      </div>
      <div className="calx-time-body">
        <div className="calx-gutter">
          {Array.from({ length: 24 }, (_, h) => (
            <div key={h} className="calx-hour" style={{ height: HOUR_PX }}>{h === 0 ? "" : fmtTime(at(from, h * 60))}</div>
          ))}
        </div>
        {days.map((d) => {
          const timed = events
            .filter((ev) => !ev.all_day && isSameDay(occurrenceDate(ev), d))
            .map((ev) => {
              const s = occurrenceDate(ev);
              const startMin = s.getHours() * 60 + s.getMinutes();
              let endMin = startMin + 30;
              if (ev.end) {
                const dur = (parseEventDate(ev.end).getTime() - parseEventDate(ev.start).getTime()) / 60_000;
                if (dur > 0) endMin = startMin + dur;
              }
              return { ev, startMin, endMin: Math.min(24 * 60, Math.max(startMin + 20, endMin)) };
            });
          return (
            <div
              key={d.toISOString()}
              className={`calx-col${isSameDay(d, now) ? " today" : ""}`}
              style={{ height: HOUR_PX * 24 }}
              onClick={(e) => onSlotClick(at(d, minutesAt(e, e.currentTarget)))}
              onDragOver={(e) => { if (e.dataTransfer.types.includes(DRAG_MIME)) e.preventDefault(); }}
              onDrop={(e) => {
                const raw = e.dataTransfer.getData(DRAG_MIME);
                if (raw) { e.preventDefault(); onMove(JSON.parse(raw), at(d, minutesAt(e, e.currentTarget))); }
              }}
            >
              {isSameDay(d, now) && <div className="calx-now" style={{ top: ((now.getHours() * 60 + now.getMinutes()) / 60) * HOUR_PX }} />}
              {layout(timed).map((p) => (
                <button
                  key={eventKey(p.ev)}
                  type="button"
                  className={`calx-block st-${p.ev.status}`}
                  style={{
                    ["--cal-color" as string]: colorOf(p.ev.path),
                    top: (p.startMin / 60) * HOUR_PX,
                    height: ((p.endMin - p.startMin) / 60) * HOUR_PX - 2,
                    left: `calc(${(p.col / p.cols) * 100}% + 2px)`,
                    width: `calc(${100 / p.cols}% - 4px)`,
                  }}
                  draggable={isDraggable(p.ev)}
                  onDragStart={(e) => startDrag(e, p.ev)}
                  onClick={(e) => { e.stopPropagation(); onEventClick(p.ev); }}
                  title={p.ev.title}
                >
                  <span className="calx-chip-title">{p.ev.title}</span>
                  <span className="calx-block-meta">
                    {fmtTime(occurrenceDate(p.ev))} <EventIcons ev={p.ev} />
                  </span>
                </button>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}
