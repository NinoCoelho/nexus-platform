// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin > Backup (master only): full-instance backup and restore.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Skeleton, toast } from "../ui";
import { useJob } from "../backup/common";
import { DestinationsCard } from "../backup/DestinationsCard";
import { GeneralCard } from "../backup/GeneralCard";
import { HistoryCard } from "../backup/HistoryCard";
import { RecoveryKitCard } from "../backup/RecoveryKitCard";
import { RestoreWizard } from "../backup/RestoreWizard";
import { ScheduleCard } from "../backup/ScheduleCard";
import { StatusCard } from "../backup/StatusCard";
import type { Backup, Job, Overview } from "../backup/types";

export default function BackupSection() {
  const { t } = useT();
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [restore, setRestore] = useState<{ initial?: { destination: string; backup: Backup } } | null>(null);
  const { job, track } = useJob("/admin/backup/job", true);
  const running = job?.state === "running";

  const refresh = useCallback(async () => {
    setError("");
    try {
      setData(await api<Overview>("GET", "/admin/backup"));
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  // a finished job changes the state and, for backup/verify, the history
  useEffect(() => {
    if (job?.state !== "done" && job?.state !== "failed") return;
    void refresh();
    if (job.kind !== "restore-check") setVersion((v) => v + 1);
  }, [job?.id, job?.state, job?.kind, refresh]);

  async function runNow() {
    setError("");
    try {
      track(await api<Job>("POST", "/admin/backup/run", {}));
      toast(t("backup.run.started"));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const failed = (job?.result as { failed_destinations?: Record<string, string> } | null)?.failed_destinations;

  return (
    <section className="wide">
      <h2>{t("backup.title")}</h2>
      <p className="settings-help">{t("backup.help")}</p>
      <div className="admin-toolbar">
        <Button variant="primary" size="compact" loading={running && job?.kind === "backup"} disabled={running || !data?.kit_created_at || !data.destinations.length} onClick={() => void runNow()}>
          {t("backup.run.now")}
        </Button>
        <Button size="compact" disabled={running || !data} onClick={() => setRestore({})}>{t("backup.restore.title")}</Button>
      </div>
      {error && <div className="banner">{error}</div>}
      {job?.state && job.kind !== "restore-check" && (
        <div className={`bk-box bk-job ${job.state === "failed" ? "bk-warn" : ""}`} role="status">
          <strong>{t(job.kind === "verify" ? "backup.job.verify" : "backup.job.backup")}</strong>
          <span className="bk-note">
            {job.state === "running" ? job.step || t("backup.job.running") : job.state === "done" ? t("backup.job.done") : job.error}
          </span>
          {failed && Object.entries(failed).map(([name, e]) => <span key={name} className="error">{name}: {e}</span>)}
        </div>
      )}
      {!data ? (
        !error && <Skeleton style={{ height: 34 }} />
      ) : (
        <>
          <StatusCard data={data} onChanged={() => void refresh()} />
          <GeneralCard data={data} onChanged={() => void refresh()} />
          <DestinationsCard destinations={data.destinations} onChanged={() => { void refresh(); setVersion((v) => v + 1); }} />
          <RecoveryKitCard createdAt={data.kit_created_at} onChanged={() => void refresh()} />
          <ScheduleCard schedule={data.schedule} destinations={data.destinations} onChanged={() => void refresh()} />
          <HistoryCard
            destinations={data.destinations}
            version={version}
            running={running}
            onJob={track}
            onRestore={(destination, backup) => setRestore({ initial: { destination, backup } })}
            onChanged={() => void refresh()}
          />
        </>
      )}
      {restore && data && (
        <RestoreWizard destinations={data.destinations} initial={restore.initial} onClose={() => setRestore(null)} />
      )}
    </section>
  );
}
