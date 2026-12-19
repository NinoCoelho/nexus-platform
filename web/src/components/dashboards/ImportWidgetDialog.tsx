// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { useT } from "../../i18n";
import { DashboardApiError, dashboards, type AppWidget } from "./api";
import VaultPicker from "./VaultPicker";

/** "Trazer widget de um app": escolhe a pasta do app, lista os widgets do `_data.md` e importa um. */
export default function ImportWidgetDialog({ open, dashboardId, onImported, onClose }: {
  open: boolean;
  dashboardId: string;
  onImported: () => void;
  onClose: () => void;
}) {
  const { t } = useT();
  const [folder, setFolder] = useState("");
  const [widgets, setWidgets] = useState<AppWidget[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => { if (open) { setFolder(""); setWidgets(null); setErr(""); } }, [open]);

  const fail = (e: unknown) =>
    setErr(e instanceof DashboardApiError && e.status === 404 ? t("dashboards.import.notFound") : (e as Error).message);

  useEffect(() => {
    if (!open || !folder) return;
    let off = false;
    setLoading(true);
    setErr("");
    dashboards.appWidgets(folder)
      .then((w) => { if (!off) setWidgets(w); })
      .catch((e) => { if (!off) { setWidgets(null); fail(e); } })
      .finally(() => { if (!off) setLoading(false); });
    return () => { off = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, folder]);

  const doImport = async (w: AppWidget) => {
    setBusy(w.id);
    setErr("");
    try { await dashboards.importWidget(dashboardId, folder, w.id); onImported(); } catch (e) { fail(e); } finally { setBusy(null); }
  };

  return (
    <Dialog open={open} wide title={t("dashboards.import.title")} onClose={onClose} actions={<Button variant="secondary" onClick={onClose}>{t("common.close")}</Button>}>
      <div className="de-form">
        <div className="field">
          <label>{t("dashboards.import.folder")}</label>
          <VaultPicker kind="dir" label={t("dashboards.import.folder")} value={folder ? [folder] : []} onChange={(v) => setFolder(v[0] ?? "")} />
          <span className="help">{t("dashboards.import.help")}</span>
        </div>
        {loading && <p className="de-note">{t("dashboards.loading")}</p>}
        {widgets && widgets.length === 0 && <p className="de-note">{t("dashboards.import.none")}</p>}
        {widgets && widgets.length > 0 && (
          <ul className="de-import-list">
            {widgets.map((w) => (
              <li key={w.id}>
                <span><strong>{w.title || w.id}</strong> <small>{w.viz_type}</small></span>
                <Button size="compact" loading={busy === w.id} onClick={() => void doImport(w)}>{t("dashboards.import.action")}</Button>
              </li>
            ))}
          </ul>
        )}
        {err && <p className="de-err" role="alert">{err}</p>}
      </div>
    </Dialog>
  );
}
