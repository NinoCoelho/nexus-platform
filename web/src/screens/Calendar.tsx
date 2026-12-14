import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { Dialog } from "../components/ui";
import "../styles/calendar.css";

type Cal = { path: string; title?: string };
type Ev = { id?: string; title?: string; start?: string; path?: string };

const DOW = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
const MONTHS = [
  "janeiro", "fevereiro", "março", "abril", "maio", "junho",
  "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
];

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

function dayKey(y: number, m: number, d: number): string {
  return `${y}-${pad(m + 1)}-${pad(d)}`;
}

function iso(y: number, m: number, d: number, time = "00:00"): string {
  return `${y}-${pad(m + 1)}-${pad(d)}T${time}:00`;
}

export default function Calendar() {
  const today = new Date();
  const [cursor, setCursor] = useState({ y: today.getFullYear(), m: today.getMonth() });
  const [calendars, setCalendars] = useState<Cal[]>([]);
  const [events, setEvents] = useState<Ev[]>([]);
  const [selectedDay, setSelectedDay] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [form, setForm] = useState({ path: "", title: "", start: "" });
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    setError("");
    try {
      const cals = await api<{ calendars: Cal[] }>("GET", "/api/vault/calendar/list");
      setCalendars((cals.calendars ?? []).map((c) => ({ path: c.path, title: c.title })));
    } catch (e) {
      setError(String(e));
    } finally {
      setLoaded(true);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  // janela visível: do primeiro ao último dia da grade (6 semanas)
  const grid = useMemo(() => {
    const first = new Date(cursor.y, cursor.m, 1);
    const offset = (first.getDay() + 6) % 7; // segunda = 0
    const start = new Date(cursor.y, cursor.m, 1 - offset);
    const cells: { y: number; m: number; d: number; other: boolean }[] = [];
    for (let i = 0; i < 42; i++) {
      const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
      cells.push({ y: d.getFullYear(), m: d.getMonth(), d: d.getDate(), other: d.getMonth() !== cursor.m });
    }
    return cells;
  }, [cursor]);

  const from = iso(grid[0].y, grid[0].m, grid[0].d);
  const to = iso(grid[41].y, grid[41].m, grid[41].d, "23:59");

  const loadEvents = useCallback(async () => {
    try {
      const data = await api<{ events: Ev[] }>(
        "GET",
        `/api/vault/calendar/events?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
      );
      setEvents(Array.isArray(data.events) ? data.events : []);
    } catch (e) {
      setError(String(e));
    }
  }, [from, to]);
  useEffect(() => { void loadEvents(); }, [loadEvents]);

  const eventsByDay = useMemo(() => {
    const map = new Map<string, Ev[]>();
    for (const ev of events) {
      const day = String(ev.start ?? "").slice(0, 10);
      if (!day) continue;
      if (!map.has(day)) map.set(day, []);
      map.get(day)!.push(ev);
    }
    return map;
  }, [events]);

  const selectedEvents = selectedDay
    ? events
        .filter((e) => String(e.start ?? "").slice(0, 10) === selectedDay)
        .sort((a, b) => String(a.start).localeCompare(String(b.start)))
    : [];
  const selectedCalendar = calendars.find((c) => c.path === form.path) ?? calendars[0];

  async function create() {
    if (!form.path || !form.title || !form.start) return;
    setError("");
    try {
      await api(
        "POST",
        `/api/vault/calendar/events?path=${encodeURIComponent(form.path)}`,
        { title: form.title, start: form.start },
      );
      setCreating(false);
      void loadEvents();
    } catch (e) {
      setError(String(e));
    }
  }

  const todayKey = dayKey(today.getFullYear(), today.getMonth(), today.getDate());
  const prev = () => setCursor((c) => (c.m === 0 ? { y: c.y - 1, m: 11 } : { y: c.y, m: c.m - 1 }));
  const next = () => setCursor((c) => (c.m === 11 ? { y: c.y + 1, m: 0 } : { y: c.y, m: c.m + 1 }));

  function startCreate(day: string) {
    setForm({ path: selectedCalendar?.path ?? "", title: "", start: `${day}T09:00` });
    setSelectedDay(day);
    setCreating(true);
  }

  function closeDay() {
    setSelectedDay(null);
    setCreating(false);
  }

  function dayTitle(key: string): string {
    const [y, m, d] = key.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  }

  return (
    <div className="cal-wrap">
      <div className="cal-toolbar">
        <h2 className="cal-title">
          <span className="cal-month">{MONTHS[cursor.m]}</span> <span className="cal-year">{cursor.y}</span>
        </h2>
        <div className="cal-nav">
          <Button variant="ghost" size="compact" onClick={prev} aria-label="mês anterior">
            <ChevronLeft size={16} />
          </Button>
          <Button variant="secondary" size="compact" onClick={() => setCursor({ y: today.getFullYear(), m: today.getMonth() })}>
            Hoje
          </Button>
          <Button variant="ghost" size="compact" onClick={next} aria-label="próximo mês">
            <ChevronRight size={16} />
          </Button>
        </div>
        <Button variant="primary" size="compact" onClick={() => startCreate(todayKey)} disabled={calendars.length === 0}>
          + Evento
        </Button>
      </div>
      {error && <p className="banner cal-banner" role="alert">{error}</p>}
      {loaded && calendars.length === 0 && !error && (
        <p className="cal-hint">
          Nenhum calendário no vault ainda. Adicione um para poder registrar eventos.
        </p>
      )}
      <div className="cal-grid" role="grid" aria-label={`${MONTHS[cursor.m]} ${cursor.y}`}>
        {DOW.map((d) => (
          <div key={d} className="cal-dow" role="columnheader">{d}</div>
        ))}
        {grid.map((cell, i) => {
          const key = dayKey(cell.y, cell.m, cell.d);
          const evs = eventsByDay.get(key) ?? [];
          const isToday = key === todayKey;
          return (
            <div
              key={i}
              className={`cal-cell${cell.other ? " other" : ""}${isToday ? " today" : ""}`}
              role="gridcell"
              tabIndex={0}
              aria-label={dayTitle(key)}
              aria-current={isToday ? "date" : undefined}
              onClick={() => setSelectedDay(key)}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelectedDay(key); } }}
            >
              <span className="day-num">{cell.d}</span>
              {evs.slice(0, 3).map((ev, j) => (
                <span key={j} className="cal-event" title={ev.title}>
                  {String(ev.start).slice(11, 16) && <span className="cal-event-time">{String(ev.start).slice(11, 16)}</span>}
                  {ev.title}
                </span>
              ))}
              {evs.length > 3 && <span className="cal-more">+{evs.length - 3} mais</span>}
            </div>
          );
        })}
      </div>
      <Dialog
        open={selectedDay !== null}
        wide
        title={selectedDay ? dayTitle(selectedDay) : ""}
        onClose={closeDay}
        actions={
          <>
            <Button variant="ghost" onClick={closeDay}>Fechar</Button>
            {!creating && selectedDay && (
              <Button variant="primary" onClick={() => startCreate(selectedDay)} disabled={calendars.length === 0}>
                + Evento neste dia
              </Button>
            )}
          </>
        }
      >
        {creating && (
          <div className="cal-form">
            <select className="input" aria-label="calendário" value={form.path} onChange={(e) => setForm({ ...form, path: e.target.value })}>
              {calendars.map((c) => <option key={c.path} value={c.path}>{c.title || c.path}</option>)}
            </select>
            <Input placeholder="título do evento" aria-label="título" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
            <Input type="datetime-local" aria-label="início" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} />
            <div className="cal-form-actions">
              <Button variant="primary" onClick={() => void create()} disabled={!form.title || !form.start || !form.path}>Criar</Button>
              <Button variant="ghost" onClick={() => setCreating(false)}>Cancelar</Button>
            </div>
          </div>
        )}
        {selectedEvents.length === 0 ? (
          <p className="empty cal-empty">Sem eventos neste dia.</p>
        ) : (
          <ul className="cal-agenda">
            {selectedEvents.map((ev, i) => (
              <li key={i}>
                <span className="cal-agenda-time">{String(ev.start).slice(11, 16) || "dia todo"}</span>
                <span className="cal-agenda-title">{ev.title}</span>
              </li>
            ))}
          </ul>
        )}
      </Dialog>
    </div>
  );
}
