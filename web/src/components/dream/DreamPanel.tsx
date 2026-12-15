import { useCallback, useEffect, useState } from "react";
import { Button } from "../Button";
import { ConfirmDialog, Badge, Dialog, toast } from "../ui";
import { RichMarkdown } from "../markdown/RichMarkdown";
import { call, errMsg, fmtDuration, fmtWhen } from "../mind/http";
import { fmtNumber, useT } from "../../i18n";
import "./dream.css";

interface Run {
  id: number; started_at: string | null; depth: string; status: string; tokens_in: number; tokens_out: number;
  duration_ms: number | null; memories_merged: number; insights_generated: number; skills_created: number; error: string | null;
}
interface Status { enabled: boolean; running: boolean; recent_runs: Run[]; budget: { used_today: number; daily_limit: number } }
interface Journal { date: string; preview: string; size: number }
interface Suggestion { name: string; filename: string; description: string; content: string }

const DEPTHS = [
  { id: "light", labelKey: "mind.dream.depth.light" },
  { id: "medium", labelKey: "mind.dream.depth.medium" },
  { id: "deep", labelKey: "mind.dream.depth.deep" },
] as const;
const RUN_STATUS: Record<string, { labelKey: "mind.dream.status.done" | "mind.dream.status.failed" | "mind.dream.status.running"; tone: "success" | "danger" | "warning" }> = {
  done: { labelKey: "mind.dream.status.done", tone: "success" },
  completed: { labelKey: "mind.dream.status.done", tone: "success" },
  failed: { labelKey: "mind.dream.status.failed", tone: "danger" },
  running: { labelKey: "mind.dream.status.running", tone: "warning" },
};

export default function DreamPanel() {
  const { t } = useT();
  const [status, setStatus] = useState<Status | null>(null);
  const [journal, setJournal] = useState<Journal[]>([]);
  const [sugs, setSugs] = useState<Suggestion[]>([]);
  const [depth, setDepth] = useState("light");
  const [running, setRunning] = useState(false);
  const [reading, setReading] = useState<{ date: string; content: string } | null>(null);
  const [dismiss, setDismiss] = useState<Suggestion | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [s, j, g] = await Promise.all([
        call<Status>("GET", "/dream/status"),
        call<{ entries: Journal[] }>("GET", "/dream/journal"),
        call<{ suggestions: Suggestion[] }>("GET", "/dream/suggestions"),
      ]);
      setStatus(s); setJournal(j.entries); setSugs(g.suggestions); setError("");
    } catch (e) { setError(errMsg(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function trigger() {
    setRunning(true);
    try {
      const r = await call<{ status: string; error: string | null }>("POST", `/dream/trigger?depth=${depth}`);
      if (r.error) toast(r.error, "error"); else toast(t("mind.dream.done"), "success");
      await load();
    } catch (e) { toast(errMsg(e), "error"); }
    finally { setRunning(false); }
  }

  async function openEntry(date: string) {
    try { setReading(await call<{ date: string; content: string }>("GET", `/dream/journal/${encodeURIComponent(date)}`)); }
    catch (e) { toast(errMsg(e), "error"); }
  }

  async function accept(s: Suggestion) {
    try {
      const r = await call<{ skill_name: string }>("POST", `/dream/suggestions/${encodeURIComponent(s.filename)}/accept`);
      toast(t("mind.dream.skillCreated", { name: r.skill_name }), "success");
      await load();
    } catch (e) { toast(errMsg(e), "error"); }
  }

  const b = status?.budget;
  const pct = b && b.daily_limit > 0 ? Math.min(100, Math.round((b.used_today / b.daily_limit) * 100)) : 0;

  return (
    <div className="dr">
      {error && <p className="banner dr-banner" role="alert">{error}</p>}
      {status && (
        <section className="dr-card">
          <div className="dr-row">
            <div className="dr-main">
              <h3 className="dr-h">{t("mind.dream.title")}</h3>
              <p className="dr-muted">
                {status.enabled ? t("mind.dream.active") : t("mind.dream.disabled")}{status.running || running ? ` · ${t("mind.dream.runningNow")}` : ""}
              </p>
            </div>
            <select className="dr-select" aria-label={t("mind.dream.depth.aria")} value={depth} onChange={(e) => setDepth(e.target.value)}>
              {DEPTHS.map((d) => <option key={d.id} value={d.id}>{t(d.labelKey)}</option>)}
            </select>
            <Button variant="primary" size="compact" loading={running} disabled={!status.enabled || status.running} onClick={() => void trigger()}>{t("mind.dream.dreamNow")}</Button>
          </div>
          {b && b.daily_limit > 0 && (
            <div className="dr-budget" title={t("mind.dream.budget.title", { used: b.used_today, limit: b.daily_limit })}>
              <div className="dr-bar"><i style={{ width: `${pct}%` }} /></div>
              <span className="dr-muted">{t("mind.dream.budget.text", { used: fmtNumber(b.used_today), limit: fmtNumber(b.daily_limit) })}</span>
            </div>
          )}
        </section>
      )}

      <h3 className="dr-section">{t("mind.dream.suggestions")} {sugs.length > 0 && `(${sugs.length})`}</h3>
      {sugs.length === 0 && <p className="dr-muted">{t("mind.dream.noSuggestions")}</p>}
      {sugs.map((s) => (
        <section key={s.filename} className="dr-card">
          <div className="dr-row">
            <div className="dr-main">
              <h4 className="dr-name">{s.name}</h4>
              {s.description && <p className="dr-muted">{s.description}</p>}
            </div>
            <Button variant="primary" size="compact" onClick={() => void accept(s)}>{t("mind.dream.accept")}</Button>
            <Button variant="ghost" size="compact" onClick={() => setDismiss(s)}>{t("mind.dream.dismiss")}</Button>
          </div>
        </section>
      ))}

      <h3 className="dr-section">{t("mind.dream.journal")}</h3>
      {journal.length === 0 && <p className="dr-muted">{t("mind.dream.noJournal")}</p>}
      <ul className="dr-list">
        {journal.map((j) => (
          <li key={j.date}>
            <button className="dr-entry" onClick={() => void openEntry(j.date)}>
              <strong>{j.date}</strong>
              <span>{j.preview.replace(/^#+\s*/gm, "").replace(/\s+/g, " ").slice(0, 140)}</span>
            </button>
          </li>
        ))}
      </ul>

      <h3 className="dr-section">{t("mind.dream.recentRuns")}</h3>
      {status && status.recent_runs.length === 0 && <p className="dr-muted">{t("mind.dream.noRuns")}</p>}
      <ul className="dr-list">
        {status?.recent_runs.map((r) => {
          const st = RUN_STATUS[r.status];
          return (
            <li key={r.id} className="dr-run">
              <span className="dr-muted">{fmtWhen(r.started_at)}</span>
              <span>{r.depth}</span>
              <Badge tone={st?.tone}>{st ? t(st.labelKey) : r.status}</Badge>
              <span className="dr-muted">{t("mind.dream.runTokens", { duration: fmtDuration(r.duration_ms), tokens: fmtNumber(r.tokens_in + r.tokens_out) })}</span>
              <span className="dr-muted">{t("mind.dream.runCounts", { merged: r.memories_merged, insights: r.insights_generated, skills: r.skills_created })}</span>
              {r.error && <span className="dr-err">{r.error}</span>}
            </li>
          );
        })}
      </ul>

      <Dialog open={!!reading} title={t("mind.dream.journalTitle", { date: reading?.date ?? "" })} onClose={() => setReading(null)} wide>
        {reading && <RichMarkdown text={reading.content} />}
      </Dialog>
      <ConfirmDialog
        open={!!dismiss}
        title={t("mind.dream.dismissTitle")}
        message={t("mind.dream.dismissMessage", { name: dismiss?.name ?? "" })}
        confirmLabel={t("mind.dream.dismiss")}
        destructive
        onConfirm={async () => {
          const s = dismiss;
          setDismiss(null);
          if (!s) return;
          try { await call("DELETE", `/dream/suggestions/${encodeURIComponent(s.filename)}`); await load(); }
          catch (e) { toast(errMsg(e), "error"); }
        }}
        onClose={() => setDismiss(null)}
      />
    </div>
  );
}
