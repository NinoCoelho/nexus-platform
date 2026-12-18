import { useEffect, useState } from "react";
import { Copy, ExternalLink, Tv } from "lucide-react";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";
import { useT } from "../../i18n";
import { DashboardApiError, dashboards, loadAclOptions, type AclOption, type PublishStatus } from "./api";
import {
  ACCESS_MODES, accessBody, dashboardPath, dashboardUrl, publishErrorKey, validateAccess,
  type Access, type AccessMode, type DashboardDoc,
} from "./editorModel";

function IdPicker({ label, options, value, onChange, manual }: {
  label: string; options: AclOption[]; value: string[]; onChange: (v: string[]) => void; manual: boolean;
}) {
  const { t } = useT();
  const [raw, setRaw] = useState("");
  const toggle = (id: string) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);
  const labelOf = (id: string) => options.find((o) => o.id === id)?.label ?? id;
  return (
    <fieldset className="de-fieldset">
      <legend>{label}</legend>
      {options.length > 0 && (
        <ul className="de-checks">
          {options.map((o) => (
            <li key={o.id}>
              <label><input type="checkbox" checked={value.includes(o.id)} onChange={() => toggle(o.id)} /> {o.label}</label>
            </li>
          ))}
        </ul>
      )}
      {manual && (
        <div className="de-manual">
          <ul className="de-chips">
            {value.map((id) => (
              <li key={id} className="de-chip"><code>{labelOf(id)}</code>
                <button type="button" onClick={() => toggle(id)} aria-label={t("dashboards.picker.remove", { path: id })}>×</button>
              </li>
            ))}
          </ul>
          <input
            className="input" value={raw} placeholder={t("dashboards.publish.manualId")} aria-label={label}
            onChange={(e) => setRaw(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); const v = raw.trim(); if (v && !value.includes(v)) onChange([...value, v]); setRaw(""); } }}
          />
        </div>
      )}
    </fieldset>
  );
}

export default function PublishDialog({ open, doc, status, onChanged, onClose }: {
  open: boolean;
  doc: DashboardDoc;
  status: PublishStatus | null;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { t } = useT();
  const [access, setAccess] = useState<Access>(doc.access);
  const [groups, setGroups] = useState<AclOption[]>([]);
  const [users, setUsers] = useState<AclOption[]>([]);
  const [aclOk, setAclOk] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [confirmSlug, setConfirmSlug] = useState(false);

  useEffect(() => {
    if (!open) return;
    setAccess(doc.access);
    setErr("");
    let off = false;
    void loadAclOptions().then((r) => { if (!off) { setGroups(r.groups); setUsers(r.users); setAclOk(r.available); } });
    return () => { off = true; };
    // reinicia só ao abrir (doc muda depois de salvar)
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

  const apply = () => {
    const bad = validateAccess(access);
    if (bad.length) { setErr(t(bad[0] as never)); return; }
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
        <Button variant="primary" loading={busy} onClick={apply}>
          {t(access.mode === "private" ? (published ? "dashboards.publish.makePrivate" : "common.save") : "dashboards.publish.publish")}
        </Button>
      </>}
    >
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
            {!aclOk && <p className="de-note">{t("dashboards.publish.aclUnavailable")}</p>}
            <IdPicker label={t("dashboards.publish.groups")} options={groups} manual={!aclOk} value={access.groups} onChange={(v) => setAccess({ ...access, groups: v })} />
            <IdPicker label={t("dashboards.publish.users")} options={users} manual={!aclOk} value={access.users} onChange={(v) => setAccess({ ...access, users: v })} />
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
