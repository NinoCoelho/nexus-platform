import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "../Button";
import { Badge, toast } from "../ui";
import { call, errMsg, fmtDuration, fmtWhen } from "../mind/http";
import "./heartbeat.css";

interface Beat {
  id: string; name: string; description: string; schedule: string; enabled: boolean; instructions: string;
  health: "healthy" | "error" | "idle" | "unknown";
  last_check: string | null; last_fired: string | null; last_error: string | null; next_due: string | null;
}
interface BeatList { heartbeats: Beat[]; scheduler_running: boolean; tick_interval: number | null; degraded?: boolean }
interface LogEntry {
  id: number; timestamp: string | null; event_title: string; status: "running" | "done" | "failed";
  error: string | null; duration_ms: number | null;
}
interface AgentEvent { event_id: string; title: string; start: string; status: string; trigger: string; calendar_title: string; rrule: string | null; assignee: string | null }

const HEALTH: Record<Beat["health"], { label: string; tone?: "success" | "danger" | "warning" }> = {
  healthy: { label: "saudável", tone: "success" },
  error: { label: "com erro", tone: "danger" },
  idle: { label: "aguardando", tone: "warning" },
  unknown: { label: "desconhecido" },
};
const STATUS_LABEL: Record<LogEntry["status"], string> = { running: "rodando", done: "concluído", failed: "falhou" };

function LogList({ id }: { id: string }) {
  const [entries, setEntries] = useState<LogEntry[] | null>(null);
  useEffect(() => {
    call<{ entries: LogEntry[] }>("GET", `/heartbeat/${encodeURIComponent(id)}/log?limit=20`)
      .then((r) => setEntries(r.entries)).catch(() => setEntries([]));
  }, [id]);
  if (!entries) return <p className="hb-muted">Carregando…</p>;
  if (!entries.length) return <p className="hb-muted">Sem disparos registrados.</p>;
  return (
    <ul className="hb-log">
      {entries.map((e) => (
        <li key={e.id}>
          <span className="hb-muted">{fmtWhen(e.timestamp)}</span>
          <span>{e.event_title || "—"}</span>
          <Badge tone={e.status === "done" ? "success" : e.status === "failed" ? "danger" : undefined}>{STATUS_LABEL[e.status]}</Badge>
          <span className="hb-muted">{fmtDuration(e.duration_ms)}</span>
          {e.error && <span className="hb-err">{e.error}</span>}
        </li>
      ))}
    </ul>
  );
}

export default function HeartbeatPanel() {
  const [data, setData] = useState<BeatList | null>(null);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await call<BeatList>("GET", "/heartbeat"));
      setError("");
    } catch (e) { setError(errMsg(e)); }
    call<{ events: AgentEvent[] }>("GET", "/heartbeat/events").then((r) => setEvents(r.events)).catch(() => setEvents([]));
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function act(id: string, fn: () => Promise<unknown>, ok: string) {
    setBusy(id);
    try { await fn(); toast(ok, "success"); await load(); }
    catch (e) { toast(errMsg(e), "error"); }
    finally { setBusy(null); }
  }

  return (
    <div className="hb">
      <div className="hb-head">
        <p className="hb-muted">
          {data
            ? `Scheduler ${data.scheduler_running ? "ativo" : "parado"}${data.tick_interval ? ` · tick ${data.tick_interval}s` : ""}${data.degraded ? " · modo degradado" : ""}`
            : ""}
        </p>
        <Button variant="ghost" size="compact" onClick={() => act("_reload", () => call("POST", "/heartbeat/reload"), "Heartbeats recarregados")} loading={busy === "_reload"}>
          <RefreshCw size={14} /> Recarregar
        </Button>
      </div>
      {error && <p className="banner hb-banner" role="alert">{error}</p>}
      {data && data.heartbeats.length === 0 && <p className="hb-empty">Nenhum heartbeat registrado.</p>}
      <div className="hb-list">
        {data?.heartbeats.map((b) => (
          <article key={b.id} className="hb-card">
            <div className="hb-row">
              <div className="hb-main">
                <h3 className="hb-name">{b.name}</h3>
                {b.description && <p className="hb-desc">{b.description}</p>}
                <p className="hb-meta">
                  <code>{b.schedule}</code> · último disparo {fmtWhen(b.last_fired)} · próximo {b.next_due === "now" ? "agora" : fmtWhen(b.next_due)}
                </p>
                {b.last_error && <p className="hb-err">{b.last_error}</p>}
              </div>
              <Badge tone={HEALTH[b.health].tone}>{HEALTH[b.health].label}</Badge>
              <label className="hb-switch">
                <input type="checkbox" checked={b.enabled} disabled={busy === b.id}
                  onChange={(e) => act(b.id, () => call("PATCH", `/heartbeat/${encodeURIComponent(b.id)}`, { enabled: e.target.checked }), e.target.checked ? "Ativado" : "Desativado")} />
                ativo
              </label>
              <Button size="compact" disabled={!b.enabled} loading={busy === `${b.id}:t`}
                onClick={() => act(`${b.id}:t`, () => call("POST", `/heartbeat/${encodeURIComponent(b.id)}/trigger`), "Disparado")}>Disparar</Button>
              <Button variant="ghost" size="compact" onClick={() => setOpen(open === b.id ? null : b.id)}>{open === b.id ? "Ocultar" : "Histórico"}</Button>
            </div>
            {open === b.id && <LogList id={b.id} />}
          </article>
        ))}
      </div>

      <h3 className="hb-section">Eventos atribuídos ao agente</h3>
      {events.length === 0 ? <p className="hb-muted">Nenhum evento de calendário atribuído ao agente.</p> : (
        <ul className="hb-log">
          {events.map((ev) => (
            <li key={`${ev.event_id}`}>
              <span className="hb-muted">{fmtWhen(ev.start)}</span>
              <span>{ev.title}</span>
              <span className="hb-muted">{ev.calendar_title}{ev.rrule ? " · recorrente" : ""}</span>
              <Badge>{ev.status}</Badge>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
