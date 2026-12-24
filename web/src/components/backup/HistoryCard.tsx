// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Backups stored on one destination and what can be done with each. */
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtBytes, fmtDateTime, useT } from "../../i18n";
import { Button } from "../Button";
import { Badge, Dialog, Skeleton, toast } from "../ui";
import { SettingsCard } from "../admin/settingsKit";
import { downloadBackup } from "./backupApi";
import { Field, PasswordDialog } from "./common";
import { codeLabel } from "./model";
import { RetentionDialog, UsageLine } from "./RetentionDialog";
import type { Backup, Destination, History, Job } from "./types";

export function HistoryCard({ destinations, version, running, onJob, onRestore, onChanged }: {
  destinations: Destination[];
  /** bumped by the parent when a job ends */
  version: number;
  running: boolean;
  onJob: (job: Job) => void;
  onRestore: (destination: string, backup: Backup) => void;
  onChanged: () => void;
}) {
  const { t } = useT();
  const [selected, setSelected] = useState("");
  const destination = destinations.find((d) => d.id === selected) ?? destinations[0];
  const id = destination?.id;
  const [history, setHistory] = useState<History | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [details, setDetails] = useState<Backup | null>(null);
  const [retention, setRetention] = useState(false);
  const [asking, setAsking] = useState<{ action: "delete" | "download"; backup: Backup } | null>(null);
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    const request = ++latest.current;
    setError("");
    setHistory(null);
    if (!id) return;
    setLoading(true);
    try {
      const out = await api<History>("GET", `/admin/backup/destinations/${id}/backups`);
      if (request === latest.current) setHistory(out);
    } catch (e) {
      if (request === latest.current) setError(errorMessage(e));
    } finally {
      if (request === latest.current) setLoading(false);
    }
  }, [id]);
  useEffect(() => {
    void refresh();
  }, [refresh, version]);

  if (!destination) return null;
  const path = (b: Backup) => `/admin/backup/destinations/${destination.id}/backups/${b.backup_id}`;

  async function act(work: () => Promise<void>) {
    setError("");
    try {
      await work();
    } catch (e) {
      setError(errorMessage(e));
    }
  }
  const verify = (b: Backup) => act(async () => onJob(await api<Job>("POST", `${path(b)}/verify`)));
  const pin = (b: Backup) =>
    act(async () => {
      await api("PUT", `${path(b)}/pin`, { pinned: !b.pinned });
      await refresh();
    });

  return (
    <SettingsCard title={t("backup.history.title")}>
      <div className="wide bk-stack">
        <Field label={t("backup.destination")}>
          <select className="input" value={destination.id} onChange={(e) => setSelected(e.target.value)}>
            {destinations.map((d) => <option key={d.id} value={d.id}>{d.id}</option>)}
          </select>
        </Field>
        {history && <UsageLine history={history} />}
        <div>
          <Button size="compact" onClick={() => setRetention(true)}>{t("backup.retention.button")}</Button>
        </div>
        {history && history.would_delete.length > 0 && (
          <span className="bk-note">{t("backup.history.pending", { n: history.would_delete.length })}</span>
        )}
        {error && <p className="error">{error}</p>}
        {loading ? (
          <Skeleton style={{ height: 34 }} />
        ) : !history ? null : history.backups.length === 0 ? (
          <p className="bk-note">{t("backup.history.empty")}</p>
        ) : (
          <div className="bk-scroll">
            <table>
              <thead>
                <tr>
                  <th>{t("backup.history.date")}</th>
                  <th>{t("backup.history.instance")}</th>
                  <th>{t("backup.history.version")}</th>
                  <th>{t("backup.history.author")}</th>
                  <th className="num">{t("backup.history.size")}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {history.backups.map((b) => (
                  <tr key={`${b.instance.id}/${b.backup_id}`}>
                    <td>
                      {fmtDateTime(b.created_at)}{" "}
                      {b.pinned && <Badge tone="accent">{t("backup.history.pinned")}</Badge>}
                      {b.corrupt && <Badge tone="danger">{t("backup.history.corrupt")}</Badge>}
                    </td>
                    <td>{b.instance.name}</td>
                    <td>{codeLabel(b.code)}</td>
                    <td>{b.created_by}</td>
                    <td className="num">{fmtBytes(b.size_on_destination)}</td>
                    <td className="admin-actions-cell">
                      <Button size="compact" variant="ghost" onClick={() => setDetails(b)}>{t("backup.history.details")}</Button>
                      <Button size="compact" variant="ghost" disabled={running} onClick={() => void verify(b)}>{t("backup.history.verify")}</Button>
                      <Button size="compact" variant="ghost" onClick={() => void pin(b)}>{b.pinned ? t("backup.history.unpin") : t("backup.history.pin")}</Button>
                      <Button size="compact" variant="ghost" disabled={running || b.corrupt} onClick={() => onRestore(destination.id, b)}>{t("backup.history.restore")}</Button>
                      <Button size="compact" variant="ghost" onClick={() => setAsking({ action: "download", backup: b })}>{t("backup.history.download")}</Button>
                      <Button size="compact" variant="ghost" onClick={() => setAsking({ action: "delete", backup: b })}>{t("backup.delete")}</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {retention && (
        <RetentionDialog
          destination={destination}
          history={history}
          onSaved={() => { onChanged(); void refresh(); }}
          onClose={() => setRetention(false)}
        />
      )}
      {asking && (
        <PasswordDialog
          title={asking.action === "delete" ? t("backup.history.deleteTitle") : t("backup.history.download")}
          message={asking.action === "delete"
            ? t("backup.history.deleteMsg", { date: fmtDateTime(asking.backup.created_at) })
            : t("backup.history.downloadMsg")}
          confirmLabel={asking.action === "delete" ? t("backup.delete") : t("backup.history.download")}
          destructive={asking.action === "delete"}
          onClose={() => setAsking(null)}
          onSubmit={async (password) => {
            if (asking.action === "download") {
              await downloadBackup(destination.id, asking.backup.backup_id, password);
              return;
            }
            await api("POST", `${path(asking.backup)}/delete`, { password });
            toast(t("backup.history.deleted"), "success");
            void refresh();
          }}
        />
      )}
      <Dialog
        open={details !== null}
        title={t("backup.history.details")}
        onClose={() => setDetails(null)}
        actions={<Button variant="primary" onClick={() => setDetails(null)}>{t("common.close")}</Button>}
      >
        {details && (
          <dl className="bk-details">
            {([
              ["ID", details.backup_id],
              [t("backup.history.date"), fmtDateTime(details.created_at)],
              [t("backup.history.instance"), `${details.instance.name} (${details.instance.id})`],
              [t("backup.history.host"), [details.instance.hostname, details.instance.os].filter(Boolean).join(" · ")],
              [t("backup.restore.publicUrl"), details.instance.public_url],
              [t("backup.restore.folder"), details.instance.home],
              [t("backup.history.version"), codeLabel(details.code)],
              [t("backup.history.author"), details.created_by],
              [t("backup.history.usersFiles"), `${details.counts?.users ?? "—"} / ${details.counts?.files ?? "—"}`],
              [t("backup.history.models"), details.include_models ? t("backup.yes") : t("backup.no")],
              [t("backup.history.size"), fmtBytes(details.size_on_destination)],
              ["SHA-256", details.sha256],
              [t("backup.restore.warnings"), details.warnings?.join("; ")],
            ] as const).filter(([, v]) => v).map(([label, v]) => (
              <div key={label}><dt>{label}</dt><dd>{v}</dd></div>
            ))}
          </dl>
        )}
      </Dialog>
    </SettingsCard>
  );
}
