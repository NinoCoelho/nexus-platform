// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import DirectoryPicker from "./DirectoryPicker";
import { Copy, ExternalLink, Tv } from "lucide-react";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";
import { useT } from "../../i18n";
import { DashboardApiError, dashboards, type PublishStatus } from "./api";
import {
  ACCESS_MODES, accessBody, dashboardPath, dashboardUrl, publishErrorKey, validateAccess,
  type Access, type AccessMode, type DashboardDoc,
} from "./editorModel";
import { useConfirm } from "../../hooks/useConfirm";

export default function PublishDialog({ open, doc, status, onChanged, onClose }: {
  open: boolean;
  doc: DashboardDoc;
  status: PublishStatus | null;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { t } = useT();
  const [access, setAccess] = useState<Access>(doc.access);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [confirmSlug, setConfirmSlug] = useState(false);

  useEffect(() => {
    if (!open) return;
    setAccess(doc.access);
    setErr("");
    // resets only on open (doc changes after saving)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const explain = (e: unknown): string => {
    if (e instanceof DashboardApiError) {
      const k = publishErrorKey(e.status, e.detail);
      return k ? `${t(k as never)}${e.message ? ` (${e.message})` : ""}` : e.message;
    }
    return (e as Error).message;
  };

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setErr("");
    try { await fn(); onChanged(); } catch (e) { setErr(explain(e)); } finally { setBusy(false); }
  };

  const [confirm, confirmEl] = useConfirm();
  const apply = async () => {
    const bad = validateAccess(access);
    if (bad.length) { setErr(t(bad[0] as never)); return; }
    if (access.mode === "private" && doc.access.mode !== "private" && !(await confirm({ title: t("dashboards.publish.makePrivate"), message: t("dashboards.publish.makePrivateConfirm", { name: doc.title || doc.id }), confirmLabel: t("dashboards.publish.makePrivate") }))) return;
    void run(async () => {
      await dashboards.setAccess(doc.id, accessBody(access));
      if (access.mode === "private") await dashboards.unpublish(doc.id);
      else await dashboards.publish(doc.id);
    });
  };

  const url = dashboardUrl(window.location.origin, doc.slug);
  const published = doc.access.mode !== "private";
  const copy = async () => {
    try { await navigator.clipboard.writeText(url); toast(t("common.copied"), "success"); } catch { toast(url, "error"); }
  };

  return (
    <Dialog
      open={open}
      wide
      title={t("dashboards.publish.title")}
      onClose={onClose}
      actions={<>
        <Button variant="secondary" onClick={onClose}>{t("common.close")}</Button>
        <Button variant="primary" loading={busy} onClick={() => void apply()}>
          {t(access.mode === "private" ? (published ? "dashboards.publish.makePrivate" : "common.save") : "dashboards.publish.publish")}
        </Button>
      </>}
    >
      {confirmEl}
      <div className="de-form">
        <fieldset className="de-fieldset">
          <legend>{t("dashboards.publish.mode")}</legend>
          {ACCESS_MODES.map((m: AccessMode) => (
            <label key={m} className="de-radio">
              <input type="radio" name="dash-mode" checked={access.mode === m} onChange={() => setAccess({ ...access, mode: m })} />
              <span><strong>{t(`dashboards.access.${m}` as never)}</strong><small>{t(`dashboards.access.${m}.help` as never)}</small></span>
            </label>
          ))}
        </fieldset>
        {access.mode === "restricted" && (
          <>
            <DirectoryPicker kind="groups" label={t("dashboards.publish.groups")} value={access.groups} onChange={(v) => setAccess({ ...access, groups: v })} />
            <DirectoryPicker kind="users" label={t("dashboards.publish.users")} value={access.users} onChange={(v) => setAccess({ ...access, users: v })} />
          </>
        )}
        <div className="field">
          <label htmlFor="dash-url">{t("dashboards.publish.address")}</label>
          <div className="de-url">
            <input id="dash-url" className="input" readOnly value={url} onFocus={(e) => e.currentTarget.select()} />
            <Button size="compact" onClick={() => void copy()} aria-label={t("dashboards.publish.copy")}><Copy size={13} /> {t("common.copy")}</Button>
          </div>
          <span className="help">{t(published ? "dashboards.publish.addressFixed" : "dashboards.publish.addressPrivate")}</span>
          <div className="de-url-links">
            <a className="dash-link" href={dashboardPath(doc.slug)} target="_blank" rel="noreferrer"><ExternalLink size={12} /> {t("dashboards.publish.open")}</a>
            <a className="dash-link" href={dashboardPath(doc.slug, true)} target="_blank" rel="noreferrer"><Tv size={12} /> {t("dashboards.publish.openTv")}</a>
          </div>
        </div>
        {status?.status === "error" && (
          <p className="de-err" role="alert">{t("dashboards.publish.lastError", { msg: status.last_error ?? status.last_error_code ?? "" })}</p>
        )}
        {err && <p className="de-err" role="alert">{err}</p>}
        <details className="de-advanced">
          <summary>{t("dashboards.publish.advanced")}</summary>
          <p className="help">{t("dashboards.publish.regenHelp")}</p>
          <Button variant="secondary" size="compact" disabled={busy} onClick={() => setConfirmSlug(true)}>{t("dashboards.publish.regen")}</Button>
        </details>
      </div>
      <ConfirmDialog
        open={confirmSlug}
        destructive
        title={t("dashboards.publish.regenTitle")}
        message={t("dashboards.publish.regenWarn", { url })}
        confirmLabel={t("dashboards.publish.regenConfirm")}
        onClose={() => setConfirmSlug(false)}
        onConfirm={() => { setConfirmSlug(false); void run(async () => { await dashboards.regenerateSlug(doc.id); if (published) await dashboards.publish(doc.id); }); }}
      />
    </Dialog>
  );
}
