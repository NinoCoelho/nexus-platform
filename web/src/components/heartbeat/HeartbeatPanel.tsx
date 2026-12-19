// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "../Button";
import { Badge, toast } from "../ui";
import { call, errMsg, fmtDuration, fmtWhen } from "../mind/http";
import { useT } from "../../i18n";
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

const HEALTH = {
  healthy: { labelKey: "mind.hb.health.healthy", tone: "success" },
  error: { labelKey: "mind.hb.health.error", tone: "danger" },
  idle: { labelKey: "mind.hb.health.idle", tone: "warning" },
  unknown: { labelKey: "mind.hb.health.unknown", tone: undefined },
} as const;
const STATUS_KEY = { running: "mind.hb.status.running", done: "mind.hb.status.done", failed: "mind.hb.status.failed" } as const;

function LogList({ id }: { id: string }) {
  const { t } = useT();
  const [entries, setEntries] = useState<LogEntry[] | null>(null);
  useEffect(() => {
    call<{ entries: LogEntry[] }>("GET", `/heartbeat/${encodeURIComponent(id)}/log?limit=20`)
      .then((r) => setEntries(r.entries)).catch(() => setEntries([]));
  }, [id]);
  if (!entries) return <p className="hb-muted">{t("mind.loading")}</p>;
  if (!entries.length) return <p className="hb-muted">{t("mind.hb.noFirings")}</p>;
  return (
    <ul className="hb-log">
      {entries.map((e) => (
        <li key={e.id}>
          <span className="hb-muted">{fmtWhen(e.timestamp)}</span>
          <span>{e.event_title || "—"}</span>
          <Badge tone={e.status === "done" ? "success" : e.status === "failed" ? "danger" : undefined}>{t(STATUS_KEY[e.status])}</Badge>
          <span className="hb-muted">{fmtDuration(e.duration_ms)}</span>
          {e.error && <span className="hb-err">{e.error}</span>}
        </li>
      ))}
    </ul>
  );
}

export default function HeartbeatPanel() {
  const { t } = useT();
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
            ? [
                t("mind.hb.scheduler", { state: data.scheduler_running ? t("mind.hb.scheduler.on") : t("mind.hb.scheduler.off") }),
                data.tick_interval ? t("mind.hb.tick", { n: data.tick_interval }) : "",
                data.degraded ? t("mind.hb.degraded") : "",
              ].filter(Boolean).join(" · ")
            : ""}
        </p>
        <Button variant="ghost" size="compact" onClick={() => act("_reload", () => call("POST", "/heartbeat/reload"), t("mind.hb.reloaded"))} loading={busy === "_reload"}>
          <RefreshCw size={14} /> {t("mind.hb.reload")}
        </Button>
      </div>
      {error && <p className="banner hb-banner" role="alert">{error}</p>}
      {data && data.heartbeats.length === 0 && <p className="hb-empty">{t("mind.hb.empty")}</p>}
      <div className="hb-list">
        {data?.heartbeats.map((b) => (
          <article key={b.id} className="hb-card">
            <div className="hb-row">
              <div className="hb-main">
                <h3 className="hb-name">{b.name}</h3>
                {b.description && <p className="hb-desc">{b.description}</p>}
                <p className="hb-meta">
                  <code>{b.schedule}</code> · {t("mind.hb.meta", { last: fmtWhen(b.last_fired), next: b.next_due === "now" ? t("mind.hb.now") : fmtWhen(b.next_due) })}
                </p>
                {b.last_error && <p className="hb-err">{b.last_error}</p>}
              </div>
              <Badge tone={HEALTH[b.health].tone}>{t(HEALTH[b.health].labelKey)}</Badge>
              <label className="hb-switch">
                <input type="checkbox" checked={b.enabled} disabled={busy === b.id}
                  onChange={(e) => act(b.id, () => call("PATCH", `/heartbeat/${encodeURIComponent(b.id)}`, { enabled: e.target.checked }), e.target.checked ? t("mind.hb.enabled") : t("mind.hb.disabled"))} />
                {t("mind.hb.active")}
              </label>
              <Button size="compact" disabled={!b.enabled} loading={busy === `${b.id}:t`}
                onClick={() => act(`${b.id}:t`, () => call("POST", `/heartbeat/${encodeURIComponent(b.id)}/trigger`), t("mind.hb.fired"))}>{t("mind.hb.fire")}</Button>
              <Button variant="ghost" size="compact" onClick={() => setOpen(open === b.id ? null : b.id)}>{open === b.id ? t("mind.hb.hide") : t("mind.hb.history")}</Button>
            </div>
            {open === b.id && <LogList id={b.id} />}
          </article>
        ))}
      </div>

      <h3 className="hb-section">{t("mind.hb.events")}</h3>
      {events.length === 0 ? <p className="hb-muted">{t("mind.hb.noEvents")}</p> : (
        <ul className="hb-log">
          {events.map((ev) => (
            <li key={`${ev.event_id}`}>
              <span className="hb-muted">{fmtWhen(ev.start)}</span>
              <span>{ev.title}</span>
              <span className="hb-muted">{ev.calendar_title}{ev.rrule ? ` · ${t("mind.hb.recurring")}` : ""}</span>
              <Badge>{ev.status}</Badge>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
