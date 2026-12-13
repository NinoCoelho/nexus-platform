import { useCallback, useEffect, useState } from "react";
import { api } from "../api";

type Cal = { path: string; title?: string };
type Ev = { id?: string; title?: string; start?: string; end?: string; path?: string };

function fmtDay(iso: string | undefined): string {
  if (!iso) return "";
  return iso.slice(0, 10);
}

export default function Calendar() {
  const [calendars, setCalendars] = useState<Cal[]>([]);
  const [events, setEvents] = useState<Ev[]>([]);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ path: "", title: "", start: "" });

  const load = useCallback(async () => {
    setError("");
    try {
      const cals = await api<{ calendars: Cal[] }>("GET", "/api/vault/calendar/list");
      setCalendars((cals.calendars ?? []).map((c) => ({ path: c.path, title: c.title })));
      const from = new Date().toISOString().slice(0, 19);
      const to = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 19);
      const data = await api<{ events: Ev[] }>(
        "GET",
        `/api/vault/calendar/events?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
      );
      const evs = (data.events ?? []).slice().sort((a, b) => String(a.start).localeCompare(String(b.start)));
      setEvents(evs);
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function create() {
    setError("");
    try {
      await api(
        "POST",
        `/api/vault/calendar/events?path=${encodeURIComponent(form.path)}`,
        { title: form.title, start: form.start },
      );
      setCreating(false);
      setForm({ path: "", title: "", start: "" });
      void load();
    } catch (e) {
      setError(String(e));
    }
  }

  const grouped = events.reduce<Record<string, Ev[]>>((acc, ev) => {
    const day = fmtDay(ev.start) || "—";
    (acc[day] ??= []).push(ev);
    return acc;
  }, {});

  return (
    <div className="placeholder">
      <h2>Calendário</h2>
      <p className="muted">Próximos 30 dias (calendários no vault, RRULE expandida)</p>
      {error && <p className="error">{error}</p>}
      <div className="row" style={{ margin: "0.8rem 0" }}>
        <button onClick={() => {
          setForm({ path: calendars[0]?.path ?? "", title: "", start: new Date().toISOString().slice(0, 16) });
          setCreating((v) => !v);
        }}>+ Evento</button>
      </div>
      {creating && (
        <div className="row" style={{ flexWrap: "wrap", margin: "0.5rem 0" }}>
          <select value={form.path} onChange={(e) => setForm({ ...form, path: e.target.value })}>
            {calendars.map((c) => <option key={c.path} value={c.path}>{c.path}</option>)}
          </select>
          <input placeholder="título" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          <input type="datetime-local" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} />
          <button onClick={() => void create()} disabled={!form.title || !form.start || !form.path}>Criar</button>
          <button onClick={() => setCreating(false)}>Cancelar</button>
        </div>
      )}
      <table>
        <tbody>
          {Object.entries(grouped).map(([day, evs]) => (
            <>
              <tr key={day}><th colSpan={3} style={{ textAlign: "left" }}>{day}</th></tr>
              {evs.map((ev, i) => (
                <tr key={`${day}-${i}`}>
                  <td style={{ width: 70 }}>{String(ev.start).slice(11, 16)}</td>
                  <td>{ev.title}</td>
                  <td className="muted">{ev.path}</td>
                </tr>
              ))}
            </>
          ))}
          {events.length === 0 && !error && (
            <tr><td className="muted">Nenhum evento nos próximos 30 dias.</td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
