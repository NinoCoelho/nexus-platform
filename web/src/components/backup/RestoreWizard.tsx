// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Restore wizard, used by Admin > Backup and by the first-account screen (`setup`).
 * The recovery kit only ever lives in this component's state. */
import { isStandalone } from "../../edition";
import { useEffect, useRef, useState } from "react";
import { api, setToken } from "../../api";
import { errorMessage, fmtBytes, fmtDateTime, useT } from "../../i18n";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { uploadBackup } from "./backupApi";
import { Check, Field, useJob } from "./common";
import { DestinationFields } from "./DestinationFields";
import { codeLabel, destForm, destPayload, destReady, restartDone, type DestForm } from "./model";
import type { Backup, CheckResult, Destination, DestType, History, Job } from "./types";

type Step = "source" | "pick" | "kit" | "check" | "confirm" | "restarting" | "rolledBack";
type Source = "configured" | "upload" | DestType;

export function RestoreWizard({ setup = false, destinations = [], initial, onClose }: {
  setup?: boolean;
  destinations?: Destination[];
  /** Started from a history row: the backup is already chosen. */
  initial?: { destination: string; backup: Backup };
  onClose: () => void;
}) {
  const { t } = useT();
  const base = setup ? "/auth/restore" : "/admin/backup";
  const restoreBase = setup ? base : `${base}/restore`;

  const [step, setStep] = useState<Step>(initial ? "kit" : "source");
  const [source, setSource] = useState<Source>(!setup && destinations.length ? "configured" : "upload");
  const [destination, setDestination] = useState(initial?.destination ?? destinations[0]?.id ?? "");
  const [form, setForm] = useState<DestForm>(destForm());
  const [files, setFiles] = useState<{ archive?: File; meta?: File }>({});
  const [progress, setProgress] = useState<number | null>(null);
  const [upload, setUpload] = useState("");
  const [backups, setBackups] = useState<Backup[]>([]);
  const [backupId, setBackupId] = useState(initial?.backup.backup_id ?? "");
  const [kit, setKit] = useState("");
  const [result, setResult] = useState<CheckResult | null>(null);
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [revoke, setRevoke] = useState(true);
  const [pause, setPause] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { job, track } = useJob(`${base}/job`);

  const inline = source !== "configured" && source !== "upload";

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
      setProgress(null);
    }
  }

  const next = () =>
    run(async () => {
      if (source === "upload") {
        const out = await uploadBackup(base, files.archive!, files.meta!, setProgress);
        setUpload(out.upload);
        setBackupId(out.backup_id);
        setStep("kit");
        return;
      }
      const list = inline
        ? await api<Backup[]>("POST", `${base}/backups`, destPayload(form))
        : (await api<History>("GET", `${base}/destinations/${destination}/backups`)).backups;
      setBackups(list);
      setBackupId(list.find((b) => !b.corrupt)?.backup_id ?? "");
      setStep("pick");
    });

  const check = () =>
    run(async () => {
      track(
        await api<Job>("POST", `${restoreBase}/check`, {
          destination: source === "configured" ? destination : "",
          spec: inline ? destPayload(form) : null,
          upload: source === "upload" ? upload : "",
          backup_id: backupId,
          kit,
        }),
      );
      setStep("check");
    });

  useEffect(() => {
    if (step !== "check") return;
    if (job?.state === "done") {
      setResult(job.result as CheckResult);
      setStep("confirm");
    } else if (job?.state === "failed") {
      setError(job.error ?? "");
      setStep("kit");
    }
  }, [job, step]);

  const bootBefore = useRef("");
  const apply = () =>
    run(async () => {
      const health = await fetch("/healthz", { cache: "no-store" }).then((r) => r.json());
      bootBefore.current = String(health.boot ?? "");
      await api("POST", `${restoreBase}/apply`, {
        password,
        confirm_name: name,
        revoke_sessions: revoke,
        pause_schedulers: pause,
      });
      setKit("");
      setPassword("");
      setStep("restarting");
    });

  // wait for the new process (another boot id), then send the person to the login
  useEffect(() => {
    if (step !== "restarting") return;
    let timer = 0;
    let stopped = false;
    async function poll() {
      let health: { users?: number; boot?: string } | null = null;
      try {
        const resp = await fetch("/healthz", { cache: "no-store", signal: AbortSignal.timeout(5000) });
        if (resp.ok) health = await resp.json();
      } catch {
        /* restarting */
      }
      if (stopped) return;
      if (restartDone(bootBefore.current, health?.boot)) {
        // a new installation that still has no account: the restore was rolled back
        if (setup && health?.users === 0) {
          const report = await fetch("/auth/restore/report").then((r) => r.json()).catch(() => null);
          setError(String(report?.error ?? ""));
          return setStep("rolledBack");
        }
        setToken(null);
        window.location.replace("/");
        return;
      }
      timer = window.setTimeout(() => void poll(), 1000);
    }
    void poll();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [step, setup]);

  const chosen = result?.backup ?? backups.find((b) => b.backup_id === backupId) ?? initial?.backup;
  const canNext =
    source === "upload" ? Boolean(files.archive && files.meta)
      : source === "configured" ? Boolean(destination)
        : destReady(form, true);
  const canApply = Boolean(result) && name === result?.backup.instance.name && (setup || isStandalone() || Boolean(password));
  const differences = result
    ? ([
        [t("backup.restore.folder"), result.differences.home],
        [t("backup.restore.publicUrl"), result.differences.public_url],
      ] as const).filter(([, [from, to]]) => (from || to) && from !== to)
    : [];
  const warnings = result?.warnings ?? [];

  let primary = null;
  if (step === "source") primary = <Button variant="primary" loading={busy} disabled={!canNext} onClick={() => void next()}>{t("backup.restore.next")}</Button>;
  if (step === "pick") primary = <Button variant="primary" disabled={!backupId} onClick={() => setStep("kit")}>{t("backup.restore.next")}</Button>;
  if (step === "kit") primary = <Button variant="primary" loading={busy} disabled={!kit.trim()} onClick={() => void check()}>{t("backup.restore.check")}</Button>;
  if (step === "confirm") primary = <Button variant="destructive" loading={busy} disabled={!canApply} onClick={() => void apply()}>{t("backup.restore.apply")}</Button>;
  const back: Partial<Record<Step, Step>> = {
    pick: "source",
    kit: initial ? undefined : source === "upload" ? "source" : "pick",
    confirm: "kit",
  };

  return (
    <Dialog
      open
      wide
      dismissible={false}
      title={t("backup.restore.title")}
      onClose={onClose}
      actions={step === "restarting" ? undefined : (
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.close")}</Button>
          {back[step] && <Button variant="ghost" disabled={busy} onClick={() => { setError(""); setStep(back[step]!); }}>{t("backup.restore.back")}</Button>}
          {primary}
        </>
      )}
    >
      <div className="bk-stack">
        {step === "source" && (
          <>
            <Field label={t("backup.restore.source")}>
              <select
                className="input"
                value={source}
                onChange={(e) => {
                  const value = e.target.value as Source;
                  setSource(value);
                  if (value !== "configured" && value !== "upload") setForm({ ...destForm(), type: value });
                }}
              >
                {!setup && destinations.length > 0 && <option value="configured">{t("backup.restore.fromDestination")}</option>}
                <option value="upload">{t("backup.restore.fromUpload")}</option>
                {setup && <option value="s3">S3</option>}
                {setup && <option value="sftp">SFTP</option>}
                {setup && <option value="local">{t("backup.dest.local")}</option>}
              </select>
            </Field>
            {source === "configured" && (
              <Field label={t("backup.destination")}>
                <select className="input" value={destination} onChange={(e) => setDestination(e.target.value)}>
                  {destinations.map((d) => <option key={d.id} value={d.id}>{d.id}</option>)}
                </select>
              </Field>
            )}
            {source === "upload" && (
              <>
                <Field label={t("backup.restore.archiveFile")}>
                  <input type="file" accept=".age" onChange={(e) => setFiles({ ...files, archive: e.target.files?.[0] })} />
                </Field>
                <Field label={t("backup.restore.metaFile")}>
                  <input type="file" accept=".json" onChange={(e) => setFiles({ ...files, meta: e.target.files?.[0] })} />
                </Field>
                {progress !== null && <progress value={progress} max={1} />}
              </>
            )}
            {inline && <DestinationFields value={form} onChange={setForm} base={base} setup />}
          </>
        )}

        {step === "pick" && (backups.length === 0 ? (
          <p className="bk-note">{t("backup.history.empty")}</p>
        ) : (
          <div className="bk-pick" role="radiogroup">
            {backups.map((b) => (
              <label key={b.backup_id} className="bk-check">
                <input type="radio" name="bk-backup" checked={backupId === b.backup_id} disabled={b.corrupt} onChange={() => setBackupId(b.backup_id)} />
                <span>
                  {fmtDateTime(b.created_at)} · {b.instance.name} · {codeLabel(b.code)} · {fmtBytes(b.size)}
                  {b.corrupt && ` · ${t("backup.history.corrupt")}`}
                </span>
              </label>
            ))}
          </div>
        ))}

        {step === "kit" && (
          <>
            {chosen && <p className="bk-note">{chosen.instance.name} · {fmtDateTime(chosen.created_at)}</p>}
            <p className="bk-note">{t("backup.restore.kitHelp")}</p>
            <Field label={t("backup.restore.kitFile")}>
              <input type="file" accept=".txt,text/plain" onChange={(e) => void e.target.files?.[0]?.text().then(setKit)} />
            </Field>
            <Field label={t("backup.restore.kitPaste")}>
              <textarea className="input bk-mono" rows={5} spellCheck={false} autoComplete="off" value={kit} onChange={(e) => setKit(e.target.value)} />
            </Field>
          </>
        )}

        {step === "check" && (
          <p role="status">{t("backup.restore.checking")}</p>
        )}

        {step === "confirm" && result && (
          <>
            <p className="bk-note">
              {result.backup.instance.name} · {fmtDateTime(result.backup.created_at)} · {codeLabel(result.backup.code)}
              {result.backup.counts?.users !== undefined && ` · ${t("backup.restore.users", { n: result.backup.counts.users })}`}
              {result.differences.os && ` · ${result.differences.os}`}
            </p>
            {differences.length > 0 && (
              <div className="bk-box">
                <strong>{t("backup.restore.differences")}</strong>
                {differences.map(([label, [from, to]]) => (
                  <span key={label} className="bk-note">{label}: <code>{from || "—"}</code> → <code>{to || "—"}</code></span>
                ))}
              </div>
            )}
            {warnings.length > 0 && (
              <div className="bk-box bk-warn">
                <strong>{t("backup.restore.warnings")}</strong>
                <ul>{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
              </div>
            )}
            <div className="bk-box bk-warn" role="alert">{t("backup.restore.shutdownOriginal")}</div>
            <Field label={t("backup.restore.typeName", { name: result.backup.instance.name })}>
              <input className="input" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
            {!setup && !isStandalone() && (
              <Field label={t("backup.yourPassword")}>
                <input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
              </Field>
            )}
            <Check checked={revoke} onChange={setRevoke}>{t("backup.restore.revoke")}</Check>
            <Check checked={pause} onChange={setPause}>{t("backup.restore.pause")}</Check>
          </>
        )}

        {step === "restarting" && <p role="status">{t("backup.restore.restarting")}</p>}
        {step === "rolledBack" && <p className="error">{t("backup.restore.rolledBack")}</p>}
        {error && <p className="error">{error}</p>}
      </div>
    </Dialog>
  );
}
