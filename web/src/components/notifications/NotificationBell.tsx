import { useMemo } from "react";
import { Bell } from "lucide-react";
import { parseDbTime, type HitlRow } from "../../hooks/useNotificationCenter";
import type { JobFeedItem } from "../../hooks/useRunningJobs";
import { useNotifications } from "./NotificationsProvider";
import { relativeTime, usePopover } from "./usePopover";

const STATUS_LABEL: Record<string, string> = {
  pending: "aguardando resposta",
  answered: "respondido",
  cancelled: "cancelado",
  timed_out: "expirou",
  expired: "expirou",
};

type Entry =
  | { type: "hitl"; at: number; row: HitlRow }
  | { type: "job"; at: number; item: JobFeedItem };

export function NotificationBell() {
  const { center, jobs, openSession } = useNotifications();
  const { open, setOpen, ref } = usePopover();

  const entries = useMemo<Entry[]>(() => {
    const all: Entry[] = [
      ...center.history.map((row): Entry => ({ type: "hitl", at: parseDbTime(row.created_at), row })),
      ...jobs.feed.map((item): Entry => ({ type: "job", at: item.at, item })),
    ];
    return all.sort((a, b) => b.at - a.at);
  }, [center.history, jobs.feed]);

  const toggle = () => {
    if (!open) {
      center.refresh();
      center.markSeen();
    }
    setOpen(!open);
  };
  const go = (sessionId: string | null) => {
    if (!sessionId || sessionId.startsWith("__")) return;
    openSession(sessionId);
    setOpen(false);
  };
  const unread = center.unreadCount;

  return (
    <div className="nt-bell" ref={ref}>
      <button
        className="nt-btn"
        onClick={toggle}
        aria-label={unread > 0 ? `Notificações, ${unread} não lidas` : "Notificações"}
        aria-haspopup="dialog"
        aria-expanded={open}
        title="Notificações"
      >
        <Bell size={16} />
        {unread > 0 && <span className="nt-badge">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div className="nt-panel" role="dialog" aria-label="Notificações">
          <div className="nt-panel-head">
            <span>Notificações</span>
            {center.pendingCount > 0 && <span className="nt-pill">{center.pendingCount} aguardando você</span>}
          </div>
          {entries.length === 0 ? (
            <p className="nt-empty">Nada por aqui ainda.</p>
          ) : (
            <ul className="nt-list">
              {entries.map((e) =>
                e.type === "hitl" ? (
                  <li key={`h-${e.row.request_id}`}>
                    <button
                      className={`nt-item ${e.row.status === "pending" ? "pending" : ""}`}
                      onClick={() => go(e.row.session_id)}
                      title="Abrir a conversa"
                    >
                      <span className="nt-item-top">
                        <span className="nt-status">{STATUS_LABEL[e.row.status] ?? e.row.status}</span>
                        <span className="nt-time">{relativeTime(e.at)}</span>
                      </span>
                      {e.row.session_title && <span className="nt-where">↳ {e.row.session_title}</span>}
                      <span className="nt-text">{e.row.prompt}</span>
                      {e.row.answer && <span className="nt-answer">→ {e.row.answer}</span>}
                    </button>
                  </li>
                ) : (
                  <li key={`j-${e.item.key}`}>
                    <button
                      className="nt-item"
                      onClick={() => go(e.item.sessionId)}
                      disabled={!e.item.sessionId}
                    >
                      <span className="nt-item-top">
                        <span className="nt-status">
                          {e.item.kind === "job_started" ? "tarefa iniciada" : "tarefa concluída"}
                        </span>
                        <span className="nt-time">{relativeTime(e.at)}</span>
                      </span>
                      <span className="nt-text">{e.item.label}</span>
                    </button>
                  </li>
                ),
              )}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
