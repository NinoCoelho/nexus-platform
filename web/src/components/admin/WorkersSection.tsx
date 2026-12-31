// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Active workers per user (supervisor status) — admin pattern:
// search, clickable row opens the detail (pid, streams, idle). Read-only.

import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import type { UserRow, WorkerRow } from "../../types";
import { Dialog, EmptyState, Skeleton } from "../ui";

export default function WorkersSection({ users }: { users: UserRow[] }) {
  const { t } = useT();
  const [workers, setWorkers] = useState<WorkerRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<WorkerRow | null>(null);

  const [restarting, setRestarting] = useState(false);
  const [busyAsk, setBusyAsk] = useState(false);

  async function restart(force: boolean, target: WorkerRow | null = detail) {
    if (!target) return;
    if (detail === null) setDetail(target); // asks for "force" confirmation in the dialog
    setRestarting(true);
    setError("");
    try {
      await api("POST", `/admin/workers/${target.user_id}/restart${force ? "?force=true" : ""}`);
      setBusyAsk(false);
      setDetail(null);
      await refresh();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setBusyAsk(true);
      else setError(errorMessage(e));
    } finally {
      setRestarting(false);
    }
  }

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setWorkers(await api<WorkerRow[]>("GET", "/admin/workers"));
      } catch (e) {
        setError(errorMessage(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const backlog = (w: WorkerRow) =>
    w.load
      ? t("org.workers.backlogValue", {
          active: w.load.runs.active,
          queued: w.load.runs.queued,
          files: w.load.index.pending,
          secs: Math.round(w.load.index.oldest_s),
        })
      : "—";

  const emails = useMemo(() => new Map(users.map((u) => [u.id, u.email])), [users]);
  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      workers.filter(
        (w) =>
          !term ||
          w.user_id.toLowerCase().includes(term) ||
          (emails.get(w.user_id) ?? "").toLowerCase().includes(term),
      ),
    [workers, term, emails],
  );

  return (
    <section className="wide">
      <h2>{t("org.workers.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.workers.searchPh")}
          value={search}
          aria-label={t("org.workers.searchAria")}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState message={workers.length === 0 ? t("org.workers.emptyNone") : t("org.workers.emptySearch")} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.workers.colUser")}</th>
              <th>{t("org.workers.colState")}</th>
              <th>PID</th>
              <th>Idle</th>
              <th>{t("org.workers.colBacklog")}</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((w) => (
              <tr
                key={w.user_id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.workers.detailAria", { user: emails.get(w.user_id) ?? w.user_id })}
                onClick={() => setDetail(w)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(w)}
              >
                <td>{emails.get(w.user_id) ?? `${w.user_id.slice(0, 8)}…`}</td>
                <td>{w.alive ? t("org.workers.alive") : t("org.workers.dead")}</td>
                <td className="num">{w.pid}</td>
                <td className="num">{w.idle_secs}s</td>
                <td>{backlog(w)}</td>
                <td>
                  <Button
                    disabled={restarting}
                    onClick={(e) => {
                      e.stopPropagation();
                      void restart(false, w);
                    }}
                  >
                    {t("org.workers.restart")}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Dialog
        open={detail !== null}
        title={t("org.workers.dialogTitle")}
        onClose={() => {
          setDetail(null);
          setBusyAsk(false);
        }}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>{t("org.workers.colUser")}</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>{t("org.workers.colState")}</span>
              <input readOnly value={detail.alive ? t("org.workers.aliveIdle", { secs: detail.idle_secs }) : t("org.workers.dead")} />
            </label>
            <label className="settings-field">
              <span>PID</span>
              <input readOnly className="num" value={detail.pid} />
            </label>
            <label className="settings-field">
              <span>{t("org.workers.activeStreams")}</span>
              <input readOnly className="num" value={detail.active_streams ?? 0} />
            </label>
            <label className="settings-field">
              <span>{t("org.workers.colBacklog")}</span>
              <input readOnly value={backlog(detail)} />
            </label>
            <p className="settings-help">
              {t("org.workers.restartHelp")}
            </p>
            {busyAsk && (
              <div className="banner">
                {t("org.workers.busyAsk")}
              </div>
            )}
            <Button
              variant="primary"
              disabled={restarting}
              onClick={() => void restart(busyAsk)}
            >
              {restarting ? t("org.workers.restarting") : busyAsk ? t("org.workers.forceRestart") : t("org.workers.restartWorker")}
            </Button>
            {detail.uds && (
              <label className="settings-field">
                <span>{t("org.workers.socket")}</span>
                <input readOnly value={detail.uds} />
              </label>
            )}
          </div>
        )}
      </Dialog>
    </section>
  );
}
