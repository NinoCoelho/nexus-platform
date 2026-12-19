// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useMemo } from "react";
import { Bell } from "lucide-react";
import { parseDbTime, type HitlRow } from "../../hooks/useNotificationCenter";
import type { JobFeedItem } from "../../hooks/useRunningJobs";
import { useNotifications } from "./NotificationsProvider";
import { relativeTime, usePopover } from "./usePopover";
import { useT, type I18nKey } from "../../i18n";

const STATUS_KEYS = new Set(["pending", "answered", "cancelled", "timed_out", "expired"]);

type Entry =
  | { type: "hitl"; at: number; row: HitlRow }
  | { type: "job"; at: number; item: JobFeedItem };

export function NotificationBell() {
  const { t } = useT();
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
        aria-label={unread > 0 ? t("notifications.bell.unread", { n: unread }) : t("notifications.bell.title")}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={t("notifications.bell.title")}
      >
        <Bell size={16} />
        {unread > 0 && <span className="nt-badge">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div className="nt-panel" role="dialog" aria-label={t("notifications.bell.title")}>
          <div className="nt-panel-head">
            <span>{t("notifications.bell.title")}</span>
            {center.pendingCount > 0 && <span className="nt-pill">{t("notifications.bell.waiting", { n: center.pendingCount })}</span>}
          </div>
          {entries.length === 0 ? (
            <p className="nt-empty">{t("notifications.bell.empty")}</p>
          ) : (
            <ul className="nt-list">
              {entries.map((e) =>
                e.type === "hitl" ? (
                  <li key={`h-${e.row.request_id}`}>
                    <button
                      className={`nt-item ${e.row.status === "pending" ? "pending" : ""}`}
                      onClick={() => go(e.row.session_id)}
                      title={t("notifications.jobs.openChat")}
                    >
                      <span className="nt-item-top">
                        <span className="nt-status">{STATUS_KEYS.has(e.row.status) ? t(`notifications.bell.status.${e.row.status}` as I18nKey) : e.row.status}</span>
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
                          {e.item.kind === "job_started" ? t("notifications.bell.jobStarted") : t("notifications.bell.jobDone")}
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
