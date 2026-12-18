import { useEffect, useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { Dialog, toast } from "../ui";
import { useT } from "../../i18n";
import { DashboardApiError, dashboards, type DashboardListItem } from "./api";
import { suggestDashboardTitle } from "./publishModel";
import "../../styles/dashboards.css";

/** Evento global para abrir um dashboard na tela Dashboards (tratado em App.tsx). */
export const OPEN_DASHBOARD_EVENT = "nxp:open-dashboard";

/** "Publicar em dashboard": copia um widget de um app para um dashboard existente ou novo (mesmo caminho do "Trazer de um app"). */
export default function PublishWidgetDialog({ open, folder, widgetId, widgetTitle, onClose }: {
  open: boolean;
  folder: string;
  widgetId: string;
  widgetTitle?: string | null;
  onClose: () => void;
}) {
  const { t } = useT();
  const [items, setItems] = useState<DashboardListItem[] | null>(null);
  const [target, setTarget] = useState<string>("new"); // id do dashboard ou "new"
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!open) return;
    let off = false;
    setItems(null); setErr(""); setBusy(false);
    setTitle(suggestDashboardTitle(widgetTitle, folder));
    dashboards.list()
      .then((l) => { if (!off) { setItems(l); setTarget(l[0]?.id ?? "new"); } })
      .catch((e) => { if (!off) { setItems([]); setTarget("new"); setErr(failMsg(e)); } });
    return () => { off = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, folder, widgetId]);

  const failMsg = (e: unknown) => {
    if (e instanceof DashboardApiError && e.status === 403) return t("dashboards.pubw.err.disabled");
    if (e instanceof DashboardApiError && e.status === 404) return t("dashboards.pubw.err.notFound");
    return (e as Error).message;
  };

  const submit = async () => {
    const isNew = target === "new";
    if (isNew && !title.trim()) return;
    setBusy(true); setErr("");
    try {
      const id = isNew ? (await dashboards.create(title.trim())).id : target;
      let d;
      try { d = await dashboards.importWidget(id, folder, widgetId); } catch (e) {
        if (isNew) await dashboards.remove(id).catch(() => undefined); // não deixa dashboard vazio órfão
        throw e;
      }
      const name = d.title || items?.find((x) => x.id === id)?.title || title.trim() || id;
      onClose();
      toast(t("dashboards.pubw.done", { title: name }), "success", {
        label: t("dashboards.pubw.open"),
        onClick: () => window.dispatchEvent(new CustomEvent(OPEN_DASHBOARD_EVENT, { detail: id })),
      });
    } catch (e) { setErr(failMsg(e)); } finally { setBusy(false); }
  };

  const ready = items !== null;
  return (
    <Dialog open={open} title={t("dashboards.pubw.title")} onClose={onClose}
      actions={<>
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="primary" loading={busy} disabled={!ready || (target === "new" && !title.trim())} onClick={() => void submit()}>{t("dashboards.pubw.submit")}</Button>
      </>}>
      <div className="de-form">
        <span className="help">{t("dashboards.pubw.help")}</span>
        {!ready && <p className="de-note">{t("dashboards.loading")}</p>}
        {ready && (
          <ul className="de-import-list de-pubw-list" role="radiogroup" aria-label={t("dashboards.pubw.existing")}>
            {items.map((d) => (
              <li key={d.id}><label>
                <input type="radio" name="pubw-target" checked={target === d.id} onChange={() => setTarget(d.id)} />
                <span><strong>{d.title || d.id}</strong></span>
              </label></li>
            ))}
            <li><label>
              <input type="radio" name="pubw-target" checked={target === "new"} onChange={() => setTarget("new")} />
              <span><strong>{t("dashboards.pubw.new")}</strong></span>
            </label></li>
          </ul>
        )}
        {ready && items.length === 0 && <p className="de-note">{t("dashboards.pubw.none")}</p>}
        {ready && target === "new" && (
          <div className="field">
            <label htmlFor="pubw-title">{t("dashboards.pubw.newTitle")}</label>
            <Input id="pubw-title" value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void submit(); }} />
          </div>
        )}
        {err && <p className="de-err" role="alert">{err}</p>}
      </div>
    </Dialog>
  );
}
