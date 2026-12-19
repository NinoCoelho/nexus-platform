// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { Copy, Plus, Trash2 } from "lucide-react";
import { Button } from "../components/Button";
import { ConfirmDialog, Dialog, toast } from "../components/ui";
import DashboardEditor from "../components/dashboards/DashboardEditor";
import { DashboardApiError, dashboards, type DashboardListItem } from "../components/dashboards/api";
import { listItemPending } from "../components/dashboards/approval";
import { dashboardUrl } from "../components/dashboards/editorModel";
import { formatStamp } from "../components/dashboards/model";
import { useT } from "../i18n";
import "../styles/dashboards.css";

export default function Dashboards({ openId, onOpenConsumed }: { openId?: string | null; onOpenConsumed?: () => void } = {}) {
  const { t } = useT();
  const [items, setItems] = useState<DashboardListItem[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(openId ?? null);
  useEffect(() => { if (openId) { setOpen(openId); onOpenConsumed?.(); } }, [openId]); // eslint-disable-line react-hooks/exhaustive-deps
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<DashboardListItem | null>(null);

  const refresh = useCallback(async () => {
    try {
      setItems(await dashboards.list());
      setDenied(false);
      setError("");
    } catch (e) {
      if (e instanceof DashboardApiError && e.status === 403) setDenied(true);
      else setError((e as Error).message);
    } finally { setLoaded(true); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  const create = async () => {
    if (!title.trim()) return;
    setBusy(true);
    try {
      const d = await dashboards.create(title.trim());
      setCreating(false);
      setTitle("");
      setOpen(d.id);
    } catch (e) { toast((e as Error).message, "error"); } finally { setBusy(false); }
  };

  const remove = async (d: DashboardListItem) => {
    try { await dashboards.remove(d.id); await refresh(); } catch (e) { toast((e as Error).message, "error"); }
  };

  const copy = async (slug: string) => {
    const url = dashboardUrl(window.location.origin, slug);
    try { await navigator.clipboard.writeText(url); toast(t("common.copied"), "success"); } catch { toast(url, "error"); }
  };

  if (open) return <DashboardEditor key={open} id={open} onBack={() => { setOpen(null); void refresh(); }} />;

  return (
    <div className="dl">
      <header className="dl-head">
        <h2 className="dl-title">{t("dashboards.title")}</h2>
        {!denied && <Button variant="primary" size="compact" onClick={() => setCreating(true)}><Plus size={14} /> {t("dashboards.new")}</Button>}
      </header>
      {denied && <p className="de-note">{t("dashboards.disabledGroup")}</p>}
      {error && <p className="de-err" role="alert">{error}</p>}
      {!denied && loaded && items.length === 0 && !error && <p className="de-note">{t("dashboards.empty")}</p>}
      <ul className="dl-list">
        {items.map((d) => (
          <li key={d.id} className="dl-item">
            <button type="button" className="dl-open" onClick={() => setOpen(d.id)} disabled={d.valid === false}>
              <span className="dl-name">{d.title || d.id}</span>
              <span className={`de-badge is-${d.access ?? "private"}`}>
                {d.valid === false ? t("dashboards.invalid") : t(`dashboards.access.${d.access ?? "private"}` as never)}
              </span>
              {listItemPending(d) && <span className="de-badge is-pending">{t("dashboards.approval.badge")}</span>}
              <span className="dl-meta">
                {t("dashboards.widgetsCount", { n: d.widgets ?? 0 })}
                {d.updated_at ? ` · ${t("dashboards.updatedAt", { when: formatStamp(d.updated_at) })}` : ""}
              </span>
            </button>
            {d.slug && (
              <span className="dl-url">
                <code>{`/d/${d.slug}`}</code>
                <button type="button" className="de-icon-btn" onClick={() => void copy(d.slug!)} aria-label={t("dashboards.publish.copy")} title={t("dashboards.publish.copy")}><Copy size={13} /></button>
              </span>
            )}
            <button type="button" className="de-icon-btn" onClick={() => setDeleting(d)} aria-label={t("dashboards.delete", { title: d.title || d.id })} title={t("common.delete")}><Trash2 size={13} /></button>
          </li>
        ))}
      </ul>
      <Dialog
        open={creating} title={t("dashboards.new")} onClose={() => setCreating(false)}
        actions={<>
          <Button variant="secondary" onClick={() => setCreating(false)}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={busy} disabled={!title.trim()} onClick={() => void create()}>{t("dashboards.create")}</Button>
        </>}
      >
        <form className="de-form" onSubmit={(e) => { e.preventDefault(); void create(); }}>
          <div className="field">
            <label htmlFor="dl-title">{t("dashboards.titleField")}</label>
            <input id="dl-title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} />
          </div>
        </form>
      </Dialog>
      <ConfirmDialog
        open={!!deleting} destructive
        title={t("dashboards.deleteTitle")} message={t("dashboards.deleteMsg", { title: deleting?.title || deleting?.id || "" })}
        confirmLabel={t("common.delete")}
        onClose={() => setDeleting(null)}
        onConfirm={() => { if (deleting) void remove(deleting); }}
      />
    </div>
  );
}
