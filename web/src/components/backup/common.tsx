// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { isStandalone } from "../../edition";
import "../../styles/backup.css";
import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Dialog } from "../ui";
import type { Job } from "./types";

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="field">
      <label className="bk-label">
        <span>{label}</span>
        {children}
      </label>
      {hint && <span className="help">{hint}</span>}
    </div>
  );
}

export function Check({ checked, onChange, children, disabled }: {
  checked: boolean; onChange: (v: boolean) => void; children: ReactNode; disabled?: boolean;
}) {
  return (
    <label className="bk-check">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>{children}</span>
    </label>
  );
}

export function CopyBlock({ text }: { text: string }) {
  const { t } = useT();
  const [copied, setCopied] = useState(false);
  return (
    <div className="bk-copy">
      <pre>{text}</pre>
      <Button size="compact" type="button" onClick={() => void navigator.clipboard?.writeText(text).then(() => setCopied(true))}>
        {copied ? t("backup.copied") : t("backup.copy")}
      </Button>
    </div>
  );
}

/** Current background job of the server, polled while it runs. */
export function useJob(url: string, loadCurrent = false) {
  const [job, setJob] = useState<Job | null>(null);
  useEffect(() => {
    if (loadCurrent) api<Job>("GET", url).then(setJob).catch(() => {});
  }, [url, loadCurrent]);
  useEffect(() => {
    if (job?.state !== "running") return;
    // a failed poll keeps the job "running": the copy below schedules the next try
    const id = window.setTimeout(() => {
      api<Job>("GET", url).then(setJob).catch(() => setJob({ ...job }));
    }, 1500);
    return () => window.clearTimeout(id);
  }, [job, url]);
  const track = useCallback((started: Job | null) => setJob(started), []);
  return { job, track };
}

/** Asks for the master password again; `onSubmit` errors stay in the dialog. */
export function PasswordDialog({ title, message, confirmLabel, destructive, onSubmit, onClose }: {
  title: string;
  message?: string;
  confirmLabel: string;
  destructive?: boolean;
  onSubmit: (password: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useT();
  const [password, setPassword] = useState("");
  const askPassword = !isStandalone(); // the local account has no password: this only confirms
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e?: FormEvent) {
    e?.preventDefault();
    if ((askPassword && !password) || busy) return;
    setBusy(true);
    setError("");
    try {
      await onSubmit(password);
      onClose();
    } catch (err) {
      // closing the "save file" window is not an error
      if (!(err instanceof DOMException && err.name === "AbortError")) setError(errorMessage(err));
      setBusy(false);
    }
  }
  return (
    <Dialog
      open
      title={title}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant={destructive ? "destructive" : "primary"} loading={busy} disabled={askPassword && !password} onClick={() => void submit()}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <form className="bk-stack" onSubmit={(e) => void submit(e)}>
        {message && <p className="bk-note">{message}</p>}
        {askPassword && <Field label={t("backup.yourPassword")}>
          <input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>}
        {error && <p className="error">{error}</p>}
      </form>
    </Dialog>
  );
}
