import { useEffect, useState } from "react";
import { Loader2, Square } from "lucide-react";
import { useNotifications } from "./NotificationsProvider";
import { usePopover } from "./usePopover";

function elapsed(startedAt: number, now: number): string {
  const s = Math.max(0, Math.floor(now / 1000 - startedAt));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}min` : `${Math.floor(m / 60)}h ${m % 60}min`;
}

/** Indicador de tarefas em segundo plano, com ação "parar". */
export function JobsIndicator() {
  const { jobs, openSession } = useNotifications();
  const { open, setOpen, ref } = usePopover();
  const [now, setNow] = useState(() => Date.now());
  const count = jobs.jobs.length;

  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [open]);

  if (count === 0) return null;
  return (
    <div className="nt-bell" ref={ref}>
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
          <div className="nt-panel-head"><span>Em execução</span></div>
          <ul className="nt-list">
            {jobs.jobs.map((j) => (
              <li key={j.id} className="nt-job">
                <button
                  className="nt-job-main"
                  disabled={!j.session_id}
                  onClick={() => {
                    if (j.session_id) {
                      openSession(j.session_id);
                      setOpen(false);
                    }
                  }}
                  title={j.session_id ? "Abrir a conversa" : undefined}
                >
                  <span className="nt-text">{j.label}</span>
                  <span className="nt-time">{j.type} · {elapsed(j.started_at, now)}</span>
                </button>
                <button className="nt-stop" onClick={() => void jobs.killJob(j.id)} title="Parar a tarefa">
                  <Square size={12} /> parar
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
