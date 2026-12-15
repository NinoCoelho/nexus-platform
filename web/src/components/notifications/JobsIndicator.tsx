import { useEffect, useState } from "react";
import { Bot, Loader2, MessageSquare, Square, Cog } from "lucide-react";
import type { RunningJob } from "../../hooks/useRunningJobs";
import { useNotifications } from "./NotificationsProvider";
import { SubagentDialog } from "./SubagentDialog";
import { usePopover } from "./usePopover";

function elapsed(startedAt: number, now: number): string {
  const s = Math.max(0, Math.floor(now / 1000 - startedAt));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}min` : `${Math.floor(m / 60)}h ${m % 60}min`;
}

const KINDS: Record<string, { name: string; Icon: typeof Bot }> = {
  chat_turn: { name: "Resposta do agente", Icon: MessageSquare },
  subagent: { name: "Subagente", Icon: Bot },
};

function describe(j: RunningJob) {
  const kind = KINDS[j.type] ?? { name: j.type.replace(/_/g, " "), Icon: Cog };
  const n = j.extra?.index != null && j.extra?.total && j.extra.total > 1 ? ` ${j.extra.index}/${j.extra.total}` : "";
  return { ...kind, name: kind.name + n, title: j.label?.trim() || "Sem descrição" };
}

/** Indicador de tarefas em segundo plano, com ação "parar". */
export function JobsIndicator() {
  const { jobs, openSession } = useNotifications();
  const { open, setOpen, ref } = usePopover();
  const [now, setNow] = useState(() => Date.now());
  const [watching, setWatching] = useState<RunningJob | null>(null);
  const count = jobs.jobs.length;

  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [open]);

  if (count === 0 && !watching) return null;
  return (
    <div className="nt-bell" ref={ref}>
      {watching && <SubagentDialog job={watching} onClose={() => setWatching(null)} />}
      <button
        className="nt-btn nt-jobs"
        onClick={() => {
          setNow(Date.now());
          setOpen(!open);
        }}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`${count} tarefa${count > 1 ? "s" : ""} em execução`}
        title="Tarefas em execução"
      >
        <Loader2 size={16} className="nt-spin" />
        <span className="nt-jobs-count">{count}</span>
      </button>
      {open && (
        <div className="nt-panel" role="dialog" aria-label="Tarefas em execução">
          <div className="nt-panel-head">
            <span>Em execução <span className="nt-pill">{count}</span></span>
            {count > 1 && (
              <button className="nt-stop nt-stop-all" onClick={() => jobs.jobs.forEach((j) => void jobs.killJob(j.id))}>
                <Square size={12} /> parar tudo
              </button>
            )}
          </div>
          <ul className="nt-list">
            {jobs.jobs.map((j) => {
              const d = describe(j);
              return (
                <li key={j.id} className="nt-job">
                  <div className="nt-job-top">
                    <span className={`nt-job-badge ${j.type}`}><d.Icon size={12} aria-hidden="true" /> {d.name}</span>
                    <span className="nt-job-elapsed"><Loader2 size={11} className="nt-spin" /> {elapsed(j.started_at, now)}</span>
                  </div>
                  <button
                    className="nt-job-main"
                    disabled={!j.session_id}
                    onClick={() => {
                      if (j.type === "subagent" && j.extra?.child_session_id) {
                        setWatching(j);
                        setOpen(false);
                      } else if (j.session_id) {
                        openSession(j.session_id);
                        setOpen(false);
                      }
                    }}
                    title={j.type === "subagent" ? "Acompanhar o subagente" : j.session_id ? "Abrir a conversa" : undefined}
                  >
                    <span className="nt-text">{d.title}</span>
                  </button>
                  <div className="nt-job-bottom">
                    <span className="nt-job-hint">
                      {j.extra?.model ? <span className="nt-chip">{j.extra.model}</span> : null}
                      <span>{j.type === "subagent" ? "Clique para acompanhar" : j.session_id ? "Clique para abrir a conversa" : ""}</span>
                    </span>
                    <button className="nt-stop" onClick={() => void jobs.killJob(j.id)} title="Parar a tarefa">
                      <Square size={11} /> parar
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
