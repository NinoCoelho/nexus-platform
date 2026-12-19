// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { useT } from "../../i18n";
import { REFRESH_VALUES, effectiveRefresh, refreshKey, type RefreshValue, type WidgetRefresh } from "./refreshModel";
import SectionPicker from "./SectionPicker";
import VaultPicker from "./VaultPicker";
import { SPEED_MAX, SPEED_MIN, TARGET_WORDS_MAX, TARGET_WORDS_MIN, WIDGET_TYPES, draftFromWidget, emptyDraft, sourceKind, validateDraft, type EditorWidget, type WidgetDraft } from "./editorModel";

const TABLE_EXTS = [".csv", ".tsv"];
/** Extensões compatíveis por tipo de widget de arquivo. */
const PATH_ACCEPT: Record<string, string[] | undefined> = {
  note: [".md"], slides: [".md"], kanban: [".md"], calendar: [".md"],
  csv: [".csv", ".tsv"], datatable: [".csv", ".tsv", ".md"],
  image: [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"],
};

/** Adicionar (initial = null) ou editar um widget: título, tipo, fonte no vault e config básica. */
export default function WidgetDialog({ open, initial, dashboardRefresh, onSave, onClose }: {
  open: boolean;
  initial: EditorWidget | null;
  dashboardRefresh: RefreshValue;
  onSave: (d: WidgetDraft) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useT();
  const [d, setD] = useState<WidgetDraft>(emptyDraft());
  const [errs, setErrs] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [serverErr, setServerErr] = useState("");

  useEffect(() => {
    if (!open) return;
    setD(initial ? draftFromWidget(initial) : emptyDraft());
    setErrs([]);
    setServerErr("");
  }, [open, initial]);

  const kind = sourceKind(d.type);
  const set = (p: Partial<WidgetDraft>) => setD((x) => ({ ...x, ...p }));

  const submit = async () => {
    const e = validateDraft(d);
    setErrs(e);
    if (e.length) return;
    setBusy(true);
    setServerErr("");
    try { await onSave(d); } catch (x) { setServerErr((x as Error).message); } finally { setBusy(false); }
  };

  return (
    <Dialog
      open={open}
      wide
      title={initial ? t("dashboards.widgetDialog.edit") : t("dashboards.widgetDialog.add")}
      onClose={onClose}
      actions={<>
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="primary" loading={busy} onClick={() => void submit()}>{t("common.save")}</Button>
      </>}
    >
      <form className="de-form" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <div className="field">
          <label htmlFor="dw-type">{t("dashboards.widgetDialog.type")}</label>
          <select id="dw-type" className="input" value={d.type} onChange={(e) => set({ type: e.target.value })}>
            {WIDGET_TYPES.map((w) => <option key={w.type} value={w.type}>{t(`dashboards.type.${w.type}` as never)}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="dw-title">{t("dashboards.widgetDialog.title")}</label>
          <input id="dw-title" className="input" value={d.title} onChange={(e) => set({ title: e.target.value })} />
        </div>
        {(kind === "path" || kind === "opt_path") && (
          <div className="field">
            <label>{t(kind === "path" ? "dashboards.widgetDialog.file" : "dashboards.widgetDialog.fileOpt")}</label>
            <VaultPicker accept={PATH_ACCEPT[d.type]} label={t("dashboards.widgetDialog.file")} value={d.path ? [d.path] : []} onChange={(v) => set({ path: v[0] ?? "", section: "" })} />
            <span className="help">{t(`dashboards.hint.${d.type}` as never)}</span>
          </div>
        )}
        {d.type === "note" && (
          <div className="field">
            <label htmlFor="dw-section">{t("dashboards.section.label")}</label>
            <SectionPicker id="dw-section" path={d.path} value={d.section} onChange={(section) => set({ section })} />
            {d.section && (
              <label className="de-check">
                <input type="checkbox" checked={d.includeChildren} onChange={(e) => set({ includeChildren: e.target.checked })} />
                {t("dashboards.section.children")}
              </label>
            )}
          </div>
        )}
        {d.type === "slides" && (
          <>
            <div className="field">
              <label htmlFor="dw-interval">{t("dashboards.slides.interval")}</label>
              <div className="de-row">
                <select id="dw-interval" className="input" value={d.interval === "auto" || d.interval === "manual" ? d.interval : "secs"}
                  onChange={(e) => set({ interval: e.target.value === "secs" ? "10" : e.target.value })}>
                  <option value="auto">{t("dashboards.slides.auto")}</option>
                  <option value="manual">{t("dashboards.slides.manual")}</option>
                  <option value="secs">{t("dashboards.slides.fixed")}</option>
                </select>
                {d.interval !== "auto" && d.interval !== "manual" && (
                  <input className="input de-num" type="number" min={5} max={300} step={1} value={d.interval}
                    aria-label={t("dashboards.slides.seconds")} onChange={(e) => set({ interval: e.target.value })} />
                )}
              </div>
              <span className="help">{t("dashboards.slides.intervalHelp")}</span>
            </div>
            <div className="field">
              <label htmlFor="dw-speed">{t("dashboards.slides.speed", { x: d.speed })}</label>
              <input id="dw-speed" type="range" min={SPEED_MIN} max={SPEED_MAX} step={0.25} value={d.speed}
                disabled={d.interval !== "auto"}
                onChange={(e) => set({ speed: Number(e.target.value) })} />
            </div>
            <div className="field">
              <label htmlFor="dw-grouping">{t("dashboards.slides.grouping")}</label>
              <select id="dw-grouping" className="input" value={d.grouping} onChange={(e) => set({ grouping: e.target.value === "per_heading" ? "per_heading" : "auto" })}>
                <option value="auto">{t("dashboards.slides.grouping.auto")}</option>
                <option value="per_heading">{t("dashboards.slides.grouping.perHeading")}</option>
              </select>
              <span className="help">{t("dashboards.slides.groupingHelp")}</span>
            </div>
            {d.grouping === "auto" && (
              <div className="field">
                <label htmlFor="dw-target">{t("dashboards.slides.targetWords")}</label>
                <input id="dw-target" className="input de-num" type="number" min={TARGET_WORDS_MIN} max={TARGET_WORDS_MAX} step={10} value={d.targetWords}
                  onChange={(e) => set({ targetWords: Number(e.target.value) })} />
                <span className="help">{t("dashboards.slides.targetWordsHelp")}</span>
              </div>
            )}
            <div className="field">
              <label htmlFor="dw-maxlevel">{t("dashboards.slides.maxLevel")}</label>
              <select id="dw-maxlevel" className="input" value={d.maxLevel} onChange={(e) => set({ maxLevel: Number(e.target.value) })}>
                {[1, 2, 3, 4, 5, 6].map((n) => <option key={n} value={n}>{n === 6 ? t("dashboards.slides.allLevels") : `H${n}`}</option>)}
              </select>
              <span className="help">{t("dashboards.slides.maxLevelHelp")}</span>
            </div>
            <label className="de-check">
              <input type="checkbox" checked={d.includeIntro} onChange={(e) => set({ includeIntro: e.target.checked })} />
              {t("dashboards.slides.intro")}
            </label>
          </>
        )}
        {kind === "query" && (
          <>
            <div className="field">
              <label>{t("dashboards.widgetDialog.tables")}</label>
              <VaultPicker multiple withFolders accept={TABLE_EXTS} label={t("dashboards.widgetDialog.tables")} value={d.tables} onChange={(v) => set({ tables: v })} />
            </div>
            <div className="field">
              <label htmlFor="dw-query">{t("dashboards.widgetDialog.query")}</label>
              <textarea id="dw-query" className="input de-code" rows={4} spellCheck={false} value={d.query} onChange={(e) => set({ query: e.target.value })} />
              <span className="help">{t("dashboards.widgetDialog.queryHelp")}</span>
            </div>
          </>
        )}
        {d.type === "text" && (
          <div className="field">
            <label htmlFor="dw-text">{t("dashboards.widgetDialog.text")}</label>
            <textarea id="dw-text" className="input" rows={4} value={d.text} onChange={(e) => set({ text: e.target.value })} />
          </div>
        )}
        <div className="field">
          <label htmlFor="dw-refresh">{t("dashboards.refresh.widget")}</label>
          <select id="dw-refresh" className="input" value={d.refresh} onChange={(e) => set({ refresh: e.target.value as WidgetRefresh })}>
            <option value="inherit">{t("dashboards.refresh.inherit")}</option>
            <option value="off">{t("dashboards.refresh.never")}</option>
            {REFRESH_VALUES.filter((v) => v !== "off").map((v) => <option key={v} value={v}>{t(refreshKey(v) as never)}</option>)}
          </select>
          <span className="help">{t("dashboards.refresh.effective", { x: t(refreshKey(effectiveRefresh(d.refresh, dashboardRefresh)) as never) })}</span>
        </div>
        {errs.length > 0 && <ul className="de-err" role="alert">{errs.map((k) => <li key={k}>{t(k as never)}</li>)}</ul>}
        {serverErr && <p className="de-err" role="alert">{serverErr}</p>}
      </form>
    </Dialog>
  );
}
