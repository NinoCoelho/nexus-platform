// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Pencil, Plus } from "lucide-react";
import { Button } from "../components/Button";
import { ConfirmDialog } from "../components/ui";
import { subscribeVaultEvents } from "../components/apps/api/events";
import * as cal from "../components/calendar/api";
import type { CalendarEvent, CalendarSummary } from "../components/calendar/api";
import CalendarDialog from "../components/calendar/CalendarDialog";
import { CAL_COLORS, colorToken, colorVar, forgetColor, migrateLegacyColors } from "../components/calendar/colors";
import { type ViewMode, parseEventDate, shiftView, startOfDay, toDateKey, toIsoUtc, viewLabel, viewWindow } from "../components/calendar/dates";
import EventDialog, { type EventDraft } from "../components/calendar/EventDialog";
import { EventIcons } from "../components/calendar/EventChip";
import MonthView from "../components/calendar/MonthView";
import TimeGrid from "../components/calendar/TimeGrid";
import { useT } from "../i18n";
import { useRemoteChange } from "../hooks/useRemoteChange";
import "../styles/calendar.css";
import "../components/calendar/calendar-ext.css";

type EventModal = { event?: CalendarEvent; start: Date } | null;
type CalModal = { existing?: CalendarSummary } | null;

const VIEWS: { mode: ViewMode; key: string }[] = [
  { mode: "day", key: "d" },
  { mode: "week", key: "w" },
  { mode: "month", key: "m" },
];
const HIDDEN_KEY = "nxp_calendar_hidden";

function slugify(s: string): string {
  return s.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^\w-]+/g, "_").replace(/^_+|_+$/g, "") || "calendario";
}

/** `onlyPath`: shows only that calendar (used by the Vault when opening a calendar-plugin file). */
export default function Calendar({ onlyPath }: { onlyPath?: string } = {}) {
  const { t } = useT();
  const [mode, setMode] = useState<ViewMode>("month");
  const [anchor, setAnchor] = useState(() => new Date());
  const [calendars, setCalendars] = useState<CalendarSummary[]>([]);
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [hidden, setHidden] = useState<Set<string>>(() => {
    try { return new Set(JSON.parse(localStorage.getItem(HIDDEN_KEY) ?? "[]") as string[]); } catch { return new Set(); }
  });
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [evModal, setEvModal] = useState<EventModal>(null);
  const [calModal, setCalModal] = useState<CalModal>(null);
  const [confirmDeleteEv, setConfirmDeleteEv] = useState(false);
  const [confirmDeleteCal, setConfirmDeleteCal] = useState(false);
  const [, bumpColors] = useState(0);

  const win = useMemo(() => viewWindow(mode, anchor), [mode, anchor]);
  const fromIso = toIsoUtc(win.from);
  const toIso = toIsoUtc(win.to);

  const loadCalendars = useCallback(async () => {
    try {
      const list = (await cal.listCalendars()).filter((c) => !onlyPath || c.path === onlyPath);
      setCalendars(list);
      // one-time migration: old browser colors -> engine
      if (await migrateLegacyColors(list, (p, color) => cal.patchCalendar(p, { color }))) {
        setCalendars((await cal.listCalendars()).filter((c) => !onlyPath || c.path === onlyPath));
      }
    } catch (e) {
      setError(cal.errMsg(e));
    } finally {
      setLoaded(true);
    }
  }, [onlyPath]);

  const markRef = useRef<() => Promise<void>>(async () => {});
  const loadEvents = useCallback(async () => {
    try {
      await markRef.current();
      setEvents(await cal.queryEvents(fromIso, toIso));
    } catch (e) {
      setError(cal.errMsg(e));
    }
  }, [fromIso, toIso]);

  useEffect(() => { void loadCalendars(); }, [loadCalendars]);
  useEffect(() => { void loadEvents(); }, [loadEvents]);

  // Other people editing a shared calendar: auto-reload when idle, else offer a refresh.
  const modalOpenRef = useRef(false);
  const remote = useRemoteChange(calendars.map((c) => c.path), {
    isIdle: () => !modalOpenRef.current,
    onChange: () => { void loadEvents(); },
  });
  markRef.current = remote.mark;

  // The agent/heartbeat also writes to the calendars: reload when it changes on disk.
  const reloadRef = useRef({ loadCalendars, loadEvents, paths: new Set<string>() });
  reloadRef.current = { loadCalendars, loadEvents, paths: new Set(calendars.map((c) => c.path)) };
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const unsub = subscribeVaultEvents((ev) => {
      if (!ev.path || !ev.path.endsWith(".md")) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        const r = reloadRef.current;
        if (!r.paths.has(ev.path!)) void r.loadCalendars();
        void r.loadEvents();
      }, 300);
    });
    return () => { clearTimeout(timer); unsub(); };
  }, []);

  const colorOf = useCallback((path: string | undefined) => {
    const i = calendars.findIndex((c) => c.path === path);
    return colorVar(colorToken(path ?? "", Math.max(0, i), calendars[i]?.color));
  }, [calendars]);

  const visibleEvents = useMemo(() => events.filter((e) => !hidden.has(e.path ?? "") && (!onlyPath || e.path === onlyPath)), [events, hidden, onlyPath]);

  function toggleHidden(path: string) {
    setHidden((h) => {
      const n = new Set(h);
      if (n.has(path)) n.delete(path); else n.add(path);
      localStorage.setItem(HIDDEN_KEY, JSON.stringify([...n]));
      return n;
    });
  }

  const openCreate = useCallback((day: Date) => {
    const start = new Date(day);
    if (start.getHours() === 0 && start.getMinutes() === 0) start.setHours(9, 0, 0, 0);
    setEvModal({ start });
  }, []);

  // Keyboard navigation: ←/→ period, T today, D/W/M view, N new event.
  const modalOpen = evModal !== null || calModal !== null || confirmDeleteEv || confirmDeleteCal;
  modalOpenRef.current = modalOpen;
  useEffect(() => {
    if (modalOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA" || el.isContentEditable)) return;
      const k = e.key.toLowerCase();
      if (e.key === "ArrowLeft") setAnchor((a) => shiftView(mode, a, -1));
      else if (e.key === "ArrowRight") setAnchor((a) => shiftView(mode, a, 1));
      else if (k === "t") setAnchor(new Date());
      else if (k === "n" && calendars.length > 0) openCreate(startOfDay(anchor));
      else {
        const v = VIEWS.find((x) => x.key === k);
        if (!v) return;
        setMode(v.mode);
      }
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [modalOpen, mode, anchor, calendars.length, openCreate]);

  async function run(fn: () => Promise<unknown>) {
    setError("");
    try {
      await fn();
      return true;
    } catch (e) {
      setError(cal.errMsg(e));
      return false;
    }
  }

  async function saveEvent(d: EventDraft) {
    const target = evModal?.event;
    const ok = await run(async () => {
      if (!target) {
        await cal.addEvent(d.path, {
          title: d.title,
          start: d.start,
          end: d.end ?? undefined,
          body: d.body,
          trigger: d.trigger || undefined,
          rrule: d.rrule || undefined,
          all_day: d.all_day,
          status: d.status,
          fire_from: d.fire_from ?? undefined,
          fire_to: d.fire_to ?? undefined,
          fire_every_min: d.fire_every_min ?? undefined,
          model: d.model ?? undefined,
          assignee: d.assignee ?? undefined,
          people: d.people.length ? d.people : undefined,
          bot: d.bot ?? undefined,
          remind_before_min: d.remind_before_min,
        });
        return;
      }
      const updates: cal.EventPatch = {
        title: d.title,
        body: d.body,
        start: d.start,
        end: d.end,
        trigger: d.trigger,
        rrule: d.rrule || null,
        all_day: d.all_day,
        fire_from: d.fire_from,
        fire_to: d.fire_to,
        fire_every_min: d.fire_every_min,
        model: d.model,
        assignee: d.assignee,
        people: d.people,
        bot: d.bot ?? "",
        remind_before_min: d.remind_before_min,
      };
      // "Completed" on a series occurrence applies only to it; the parent stays scheduled.
      const occ = target.occurrence_start;
      if (target.rrule && occ) {
        const wasDone = (target.completed_occurrences ?? []).includes(occ);
        if (d.status === "done" && !wasDone) updates.complete_occurrence = occ;
        else if (d.status !== "done" && wasDone) {
          updates.uncomplete_occurrence = occ;
          if (d.status !== "scheduled") updates.status = d.status;
        } else if (d.status !== "done") updates.status = d.status;
      } else {
        updates.status = d.status;
      }
      await cal.patchEvent(d.path, target.id, updates);
    });
    if (ok) {
      setEvModal(null);
      void loadEvents();
      void loadCalendars();
    }
  }

  async function removeEvent() {
    const ev = evModal?.event;
    if (!ev?.path) return;
    if (await run(() => cal.deleteEvent(ev.path!, ev.id))) {
      setEvModal(null);
      void loadEvents();
      void loadCalendars();
    }
  }

  async function fireNow() {
    const ev = evModal?.event;
    if (!ev?.path) return;
    if (await run(() => cal.fireEvent(ev.path!, ev.id))) {
      setEvModal(null);
      void loadEvents();
    }
  }

  /** A person marks the event (or this occurrence of a series) done / not done. */
  async function toggleComplete() {
    const ev = evModal?.event;
    if (!ev?.path) return;
    const done = ev.completed ?? ev.status === "done";
    const occ = ev.rrule ? ev.occurrence_start : undefined;
    const call = done ? cal.reopenEvent : cal.completeEvent;
    if (await run(() => call(ev.path!, ev.id, occ))) {
      setEvModal(null);
      void loadEvents();
    }
  }

  /** Drag and drop: only changes the start; the engine preserves the duration. */
  async function moveEvent(ref: { path: string; id: string }, when: Date) {
    const ev = events.find((e) => e.path === ref.path && e.id === ref.id);
    if (!ev || ev.rrule) return;
    let start: string;
    if (ev.all_day) {
      start = toDateKey(when);
    } else {
      const old = parseEventDate(ev.start);
      const next = new Date(when);
      // month: keeps the original time; week/day: uses the dropped time
      if (mode === "month") next.setHours(old.getHours(), old.getMinutes(), 0, 0);
      start = toIsoUtc(next);
    }
    if (start === ev.start) return;
    // optimistic update; reloads right after with the engine's truth
    setEvents((list) => list.map((e) => (e === ev ? { ...e, start, occurrence_start: undefined } : e)));
    await run(() => cal.patchEvent(ref.path, ref.id, { start }));
    void loadEvents();
  }

  async function saveCalendar(v: { title: string; color: string }) {
    const existing = calModal?.existing;
    let path = existing?.path ?? "";
    const ok = await run(async () => {
      if (existing) {
        await cal.patchCalendar(existing.path, { title: v.title, color: v.color });
      } else {
        const taken = new Set(calendars.map((c) => c.path.toLowerCase()));
        const slug = slugify(v.title);
        path = `Calendars/${slug}.md`;
        for (let n = 2; taken.has(path.toLowerCase()); n++) path = `Calendars/${slug}-${n}.md`;
        await cal.createCalendar(path, v.title);
        await cal.patchCalendar(path, { color: v.color });
      }
    });
    if (ok) {
      bumpColors((n) => n + 1);
      setCalModal(null);
      void loadCalendars();
      void loadEvents();
    }
  }

  async function removeCalendar() {
    const ex = calModal?.existing;
    if (!ex) return;
    if (await run(() => cal.deleteCalendar(ex.path))) {
      forgetColor(ex.path);
      setCalModal(null);
      void loadCalendars();
      void loadEvents();
    }
  }

  const defaultPath = calendars.find((c) => !hidden.has(c.path))?.path ?? calendars[0]?.path ?? "";
  const label = viewLabel(mode, anchor);

  return (
    <div className="cal-wrap">
      <div className="cal-toolbar">
        <h2 className="cal-title">{label}</h2>
        <div className="cal-nav">
          <Button variant="ghost" size="compact" onClick={() => setAnchor((a) => shiftView(mode, a, -1))} aria-label={t("calendar.nav.prev")}>
            <ChevronLeft size={16} />
          </Button>
          <Button variant="secondary" size="compact" onClick={() => setAnchor(new Date())} title={t("calendar.nav.todayTitle")}>{t("calendar.nav.today")}</Button>
          <Button variant="ghost" size="compact" onClick={() => setAnchor((a) => shiftView(mode, a, 1))} aria-label={t("calendar.nav.next")}>
            <ChevronRight size={16} />
          </Button>
        </div>
        <div className="calx-seg" role="group" aria-label={t("calendar.view.group")}>
          {VIEWS.map((v) => {
            const label = t(`calendar.view.${v.mode}`);
            return (
            <button key={v.mode} type="button" className={mode === v.mode ? "on" : ""} aria-pressed={mode === v.mode} title={`${label} (${v.key.toUpperCase()})`} onClick={() => setMode(v.mode)}>
              {label}
            </button>
            );
          })}
        </div>
        <Button variant="primary" size="compact" onClick={() => openCreate(startOfDay(anchor))} disabled={calendars.length === 0} title={t("calendar.event.addTitle")}>
          {t("calendar.event.add")}
        </Button>
      </div>
      {error && <p className="banner cal-banner" role="alert">{error}</p>}
      {remote.stale && (
        <p className="banner cal-banner" role="status">
          {t("calendar.changedRemote")}{" "}
          <Button variant="secondary" size="compact" onClick={() => void loadEvents()}>{t("calendar.refresh")}</Button>
        </p>
      )}
      {loaded && calendars.length === 0 && !error && (
        <p className="cal-hint">{t("calendar.empty")}</p>
      )}
      <div className="calx-body">
        <aside className="calx-side" aria-label={t("calendar.side.aria")}>
          <h3>{t("calendar.side.title")}</h3>
          {calendars.map((c, i) => (
            <div key={c.path} className="calx-calrow" style={{ ["--cal-color" as string]: colorVar(colorToken(c.path, i, c.color)) }}>
              <label title={c.path}>
                <input type="checkbox" checked={!hidden.has(c.path)} onChange={() => toggleHidden(c.path)} aria-label={t("calendar.side.show", { name: c.title || c.path })} />
                <span className="calx-dot" />
                <span className="name">{c.title || c.path}</span>
              </label>
              <Button variant="ghost" size="compact" aria-label={t("calendar.side.edit", { name: c.title || c.path })} onClick={() => setCalModal({ existing: c })}>
                <Pencil size={13} />
              </Button>
            </div>
          ))}
          <Button variant="ghost" size="compact" onClick={() => setCalModal({})} style={{ justifyContent: "flex-start" }}>
            <Plus size={14} /> {t("calendar.side.new")}
          </Button>
          <div className="calx-legend" aria-hidden>
            <span><EventIcons ev={{ id: "", title: "", start: "", status: "scheduled", assignee: "agent" }} /> {t("calendar.marker.agent")}</span>
            <span><EventIcons ev={{ id: "", title: "", start: "", status: "scheduled", assignee: "user" }} /> {t("calendar.marker.alarm")}</span>
            <span><EventIcons ev={{ id: "", title: "", start: "", status: "scheduled", rrule: "FREQ=DAILY" }} /> {t("calendar.marker.recurring")}</span>
            <span>{t("calendar.legend.keys")}</span>
          </div>
        </aside>
        <main>
          {mode === "month" ? (
            <MonthView
              anchor={anchor}
              events={visibleEvents}
              colorOf={colorOf}
              onDayClick={openCreate}
              onEventClick={(ev) => setEvModal({ event: ev, start: parseEventDate(ev.start) })}
              onMove={(r, d) => void moveEvent(r, d)}
            />
          ) : (
            <TimeGrid
              mode={mode}
              anchor={anchor}
              events={visibleEvents}
              colorOf={colorOf}
              onSlotClick={openCreate}
              onEventClick={(ev) => setEvModal({ event: ev, start: parseEventDate(ev.start) })}
              onMove={(r, d) => void moveEvent(r, d)}
            />
          )}
        </main>
      </div>

      {evModal && (
        <EventDialog
          key={evModal.event ? `${evModal.event.path}:${evModal.event.id}:${evModal.event.occurrence_start}` : "new"}
          event={evModal.event}
          defaultStart={evModal.start}
          defaultDurationMin={60}
          calendars={calendars}
          defaultPath={defaultPath}
          onSave={(d) => void saveEvent(d)}
          onDelete={() => setConfirmDeleteEv(true)}
          onFire={() => void fireNow()}
          onToggleComplete={() => void toggleComplete()}
          onClose={() => { if (!confirmDeleteEv) setEvModal(null); }}
        />
      )}
      <ConfirmDialog
        open={confirmDeleteEv}
        destructive
        title={t("calendar.delete.eventTitle")}
        message={
          evModal?.event?.rrule
            ? t("calendar.delete.eventSeries", { title: evModal.event.title })
            : t("calendar.delete.event", { title: evModal?.event?.title ?? "" })
        }
        confirmLabel={t("calendar.action.delete")}
        onConfirm={() => void removeEvent()}
        onClose={() => setConfirmDeleteEv(false)}
      />
      {calModal && (
        <CalendarDialog
          key={calModal.existing?.path ?? "new"}
          existing={calModal.existing}
          colorToken={
            calModal.existing
              ? colorToken(calModal.existing.path, calendars.findIndex((c) => c.path === calModal.existing!.path), calModal.existing.color)
              : CAL_COLORS[calendars.length % CAL_COLORS.length].token
          }
          onSave={(v) => void saveCalendar(v)}
          onDelete={() => setConfirmDeleteCal(true)}
          onClose={() => { if (!confirmDeleteCal) setCalModal(null); }}
        />
      )}
      <ConfirmDialog
        open={confirmDeleteCal}
        destructive
        title={t("calendar.delete.calTitle")}
        message={t("calendar.delete.cal", { title: calModal?.existing?.title ?? "", n: calModal?.existing?.event_count ?? 0 })}
        confirmLabel={t("calendar.action.delete")}
        onConfirm={() => void removeCalendar()}
        onClose={() => setConfirmDeleteCal(false)}
      />
    </div>
  );
}
