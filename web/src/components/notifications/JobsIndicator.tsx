// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Bot, Loader2, MessageSquare, Square, Cog } from "lucide-react";
import type { RunningJob } from "../../hooks/useRunningJobs";
import { useNotifications } from "./NotificationsProvider";
import { SubagentDialog } from "./SubagentDialog";
import { usePopover } from "./usePopover";
import { t as tr, useT } from "../../i18n";
import { useConfirm } from "../../hooks/useConfirm";

function elapsed(startedAt: number, now: number): string {
  const s = Math.max(0, Math.floor(now / 1000 - startedAt));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}min` : `${Math.floor(m / 60)}h ${m % 60}min`;
}

const KINDS: Record<string, { key: "notifications.jobs.kind.chat_turn" | "notifications.jobs.kind.subagent"; Icon: typeof Bot }> = {
  chat_turn: { key: "notifications.jobs.kind.chat_turn", Icon: MessageSquare },
  subagent: { key: "notifications.jobs.kind.subagent", Icon: Bot },
};

function describe(j: RunningJob) {
  const known = KINDS[j.type];
  const kind = known ? { name: tr(known.key), Icon: known.Icon } : { name: j.type.replace(/_/g, " "), Icon: Cog };
  const n = j.extra?.index != null && j.extra?.total && j.extra.total > 1 ? ` ${j.extra.index}/${j.extra.total}` : "";
  return { ...kind, name: kind.name + n, title: j.label?.trim() || tr("notifications.jobs.noDescription") };
}

/** Background tasks indicator, with a "stop" action. */
export function JobsIndicator() {
  const { jobs, openSession } = useNotifications();
  const { t } = useT();
  const { open, setOpen, ref } = usePopover();
  const [now, setNow] = useState(() => Date.now());
  const [watching, setWatching] = useState<RunningJob | null>(null);
  const count = jobs.jobs.length;

  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [open]);

  const [confirm, confirmEl] = useConfirm();
  const stopOne = async (id: string, name: string) => {
    if (!(await confirm({ title: t("notifications.jobs.stop"), message: t("notifications.jobs.stopConfirm", { name }), confirmLabel: t("notifications.jobs.stop") }))) return;
    await jobs.killJob(id);
  };
  const stopAll = async () => {
    const ids = jobs.jobs.map((j) => j.id);
    if (!(await confirm({ title: t("notifications.jobs.stopAll"), message: t("notifications.jobs.stopAllConfirm", { n: ids.length }), confirmLabel: t("notifications.jobs.stopAll") }))) return;
    ids.forEach((id) => void jobs.killJob(id));
  };

  if (count === 0 && !watching) return confirmEl;
  return (
    <div className="nt-bell" ref={ref}>
      {confirmEl}
      {watching && <SubagentDialog job={watching} onClose={() => setWatching(null)} />}
      <button
        className="nt-btn nt-jobs"
        onClick={() => {
          setNow(Date.now());
          setOpen(!open);
        }}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={t("notifications.jobs.aria", { n: count })}
        title={t("notifications.jobs.title")}
      >
        <Loader2 size={16} className="nt-spin" />
        <span className="nt-jobs-count">{count}</span>
      </button>
      {open && (
        <div className="nt-panel" role="dialog" aria-label={t("notifications.jobs.title")}>
          <div className="nt-panel-head">
            <span>{t("notifications.jobs.running")} <span className="nt-pill">{count}</span></span>
            {count > 1 && (
              <button className="nt-stop nt-stop-all" onClick={() => void stopAll()}>
                <Square size={12} /> {t("notifications.jobs.stopAll")}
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
                    title={j.type === "subagent" ? t("notifications.jobs.watchSubagent") : j.session_id ? t("notifications.jobs.openChat") : undefined}
                  >
                    <span className="nt-text">{d.title}</span>
                  </button>
                  <div className="nt-job-bottom">
                    <span className="nt-job-hint">
                      {j.extra?.model ? <span className="nt-chip">{j.extra.model}</span> : null}
                      <span>{j.type === "subagent" ? t("notifications.jobs.hintWatch") : j.session_id ? t("notifications.jobs.hintOpen") : ""}</span>
                    </span>
                    <button className="nt-stop" onClick={() => void stopOne(j.id, d.title)} title={t("notifications.jobs.stopTitle")}>
                      <Square size={11} /> {t("notifications.jobs.stop")}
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
