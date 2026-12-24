// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Where the backups stand: last and next run, warnings, last restore. */
import { useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDateTime, useT } from "../../i18n";
import { Button } from "../Button";
import { SettingsCard } from "../admin/settingsKit";
import type { Overview } from "./types";

export function StatusCard({ data, onChanged }: { data: Overview; onChanged: () => void }) {
  const { t } = useT();
  const [error, setError] = useState("");
  const { state, last_restore: restore } = data;
  const when = (v?: string | null) => (v ? fmtDateTime(v) : t("backup.status.never"));

  async function resume() {
    try {
      await api("POST", "/admin/backup/schedulers/resume");
      onChanged();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  return (
    <SettingsCard title={t("backup.status.title")}>
      <div className="wide bk-stack">
        <div className="admin-stats-row">
          <div className="admin-stat"><span className="bk-note">{t("backup.status.lastSuccess")}</span><strong>{when(state.last_success_at)}</strong></div>
          <div className="admin-stat"><span className="bk-note">{t("backup.status.lastAttempt")}</span><strong>{when(state.last_attempt_at)}</strong></div>
          <div className="admin-stat">
            <span className="bk-note">{t("backup.status.next")}</span>
            <strong>{data.next_run_at ? fmtDateTime(data.next_run_at) : t("backup.status.noSchedule")}</strong>
          </div>
        </div>
        {!data.kit_created_at && <div className="bk-box bk-warn">{t("backup.status.noKit")}</div>}
        {data.stale && <div className="bk-box bk-warn" role="alert">{t("backup.status.stale")}</div>}
        {state.last_error && <div className="banner" role="alert">{t("backup.status.error", { error: state.last_error })}</div>}
        {state.alerts?.map((a) => <div key={a} className="bk-box bk-warn">{a}</div>)}
        {!data.timer_active && (
          <div className="bk-box bk-warn">
            {t("backup.status.noTimer")}
            <code>nexus-platform-backup schedule install</code>
          </div>
        )}
        {data.schedulers_paused && (
          <div className="bk-box bk-warn">
            {t("backup.status.paused")}
            <div><Button size="compact" onClick={() => void resume()}>{t("backup.status.resume")}</Button></div>
          </div>
        )}
        {restore && (
          <div className={`bk-box ${restore.ok ? "" : "bk-warn"}`}>
            <strong>{restore.ok ? t("backup.status.restoreOk") : t("backup.status.restoreFailed")}</strong>
            {restore.restored_at && <span className="bk-note">{fmtDateTime(restore.restored_at)} · {restore.backup_id}</span>}
            {restore.error && <span className="error">{restore.error}</span>}
            {restore.previous && <span className="bk-note">{t("backup.status.previous")} <code>{restore.previous}</code></span>}
            {restore.warnings && restore.warnings.length > 0 && <ul>{restore.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
          </div>
        )}
        {error && <p className="error">{error}</p>}
      </div>
    </SettingsCard>
  );
}
