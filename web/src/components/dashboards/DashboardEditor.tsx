// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactGridLayout, { verticalCompactor, type Layout } from "react-grid-layout";
import { ArrowLeft, Download, Eye, GripVertical, MessageSquare, Pencil, Plus, RefreshCw, Share2, Trash2 } from "lucide-react";
import "react-grid-layout/css/styles.css";
import "react-resizable/css/styles.css";
import { Button } from "../Button";
import { ConfirmDialog, toast } from "../ui";
import { useT } from "../../i18n";
import { brandingToCssVars } from "../../branding";
import { DashboardApiError, dashboards, type PublishStatus } from "./api";
import ApprovalBanner from "./ApprovalBanner";
import { applyRenamed, derivePendingApproval, validateTitle } from "./approval";
import { DashboardGrid, WidgetContent } from "./DashboardGrid";
import EditorChat from "./EditorChat";
import ImportWidgetDialog from "./ImportWidgetDialog";
import PublishDialog from "./PublishDialog";
import { isStandalone } from "../../edition";
import WidgetDialog from "./WidgetDialog";
import { REFRESH_VALUES, normDashboardRefresh, refreshKey } from "./refreshModel";
import {
  COLS, applyPositions, createLayoutSaver, draftToPayload, newWidgetPayload, nudge, toPositions, widgetsToLayout,
  type DashboardDoc, type EditorWidget, type Pos, type WidgetDraft,
} from "./editorModel";
import type { Snapshot, SnapshotWidget } from "./model";
import "../../styles/dashboards.css";

const ROW_H = 64; // = viewer --dash-unit: what you see here is what gets published
const GAP = 12;
const SAVE_DELAY = 600;

// The canvas only exists after the doc loads (there is an early return before), so a
// "mount" ref (useContainerWidth) never saw it. Observes the element as soon as it appears.
function useElementWidth(el: HTMLElement | null): number {
  const [w, setW] = useState(0);
  useEffect(() => {
    if (!el) return;
    const measure = () => setW(Math.round(el.clientWidth));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return w;
}

function EditableTitle({ title, onSave }: { title: string; onSave: (t: string) => Promise<void> }) {
  const { t } = useT();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(title);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const done = useRef(false); // avoids saving again on the blur that Enter/Esc triggers

  const start = () => { done.current = false; setValue(title); setErr(""); setEditing(true); };
  const cancel = () => { done.current = true; setEditing(false); setErr(""); };
  const commit = async () => {
    if (done.current || busy) return;
    const c = validateTitle(value);
    if (!c.ok) { setErr(t(`dashboards.rename.err.${c.error}` as never, { max: 80 })); return; }
    if (c.title === title) { cancel(); return; }
    done.current = true;
    setBusy(true);
    try { await onSave(c.title); setEditing(false); setErr(""); }
    catch (e) { done.current = false; setErr((e as Error).message); }
    finally { setBusy(false); }
  };

  if (!editing) {
    return (
      <span className="de-title-wrap">
        <h2 className="de-title" title={title}>{title}</h2>
        <button type="button" className="de-icon-btn" aria-label={t("dashboards.rename.action")} title={t("dashboards.rename.help")} onClick={start}><Pencil size={12} /></button>
      </span>
    );
  }
  return (
    <form className="de-title-form" onSubmit={(e) => { e.preventDefault(); void commit(); }}>
      <input
        className="input de-title-input" value={value} maxLength={80} autoFocus disabled={busy}
        aria-label={t("dashboards.rename.field")} aria-invalid={!!err} aria-describedby="de-title-help"
        onChange={(e) => { setValue(e.target.value); setErr(""); }}
        onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); cancel(); } }}
        onBlur={() => { if (!err) void commit(); }}
      />
      <small id="de-title-help" className={err ? "de-title-err" : "de-note"} role={err ? "alert" : undefined} style={{ padding: 0 }}>{err || t("dashboards.rename.help")}</small>
    </form>
  );
}

export default function DashboardEditor({ id, onBack }: { id: string; onBack: () => void }) {
  const { t } = useT();
  const [doc, setDoc] = useState<DashboardDoc | null>(null);
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [status, setStatus] = useState<PublishStatus | null>(null);
  const [pos, setPos] = useState<Record<string, Pos>>({});
  const [mode, setMode] = useState<"edit" | "preview">("edit");
  const [chatOpen, setChatOpen] = useState(true);
  const [error, setError] = useState("");
  const [widgetDlg, setWidgetDlg] = useState<{ widget: EditorWidget | null } | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [canvas, setCanvas] = useState<HTMLDivElement | null>(null);
  const width = useElementWidth(canvas);
  const mounted = width > 0;
  const seq = useRef(0);

  const reloadRef = useRef<() => Promise<void>>(async () => {});
  const saver = useMemo(() => createLayoutSaver({}, {
    delay: SAVE_DELAY,
    save: async (patches) => {
      await Promise.all(patches.map(({ id: wid, x, y, w, h }) => dashboards.updateWidget(id, wid, { x, y, w, h })));
    },
    onRollback: (committed, err) => {
      setPos(committed);
      toast(t("dashboards.editor.saveFailed", { msg: (err as Error).message }), "error");
      void reloadRef.current();
    },
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [id]);

  // The publisher sends to the gateway right after the mutation (short debounce): rechecks the "published" status.
  const refreshStatus = useCallback(() => {
    for (const ms of [700, 2500]) {
      window.setTimeout(() => { void dashboards.get(id).then((d) => setStatus(d.publish_status)).catch(() => undefined); }, ms);
    }
  }, [id]);

  const reload = useCallback(async () => {
    const n = ++seq.current;
    try {
      await saver.flush(); // does not lose a recent drag on reload
      const [d, s] = await Promise.all([dashboards.get(id), dashboards.snapshot(id)]);
      if (n !== seq.current) return; // a newer reload arrived
      const p = toPositions(d.dashboard.widgets);
      saver.reset(p);
      setDoc(d.dashboard);
      setStatus(d.publish_status);
      setSnap(s.snapshot);
      setPos(p);
      setError("");
      refreshStatus();
    } catch (e) {
      if (n === seq.current) setError((e as Error).message);
    }
  }, [id, saver, refreshStatus]);
  reloadRef.current = reload;
  useEffect(() => { void reload(); return () => { void saver.flush(); }; }, [reload, saver]);

  const commit = (next: Record<string, Pos>) => { setPos(next); saver.push(next); };
  const onLayoutStop = (layout: Layout) => commit(toPositions(layout));

  // Alternativa de teclado ao arrastar: setas movem, Shift+setas redimensionam.
  const onItemKey = (wid: string, e: React.KeyboardEvent) => {
    const cur = pos[wid];
    if (!cur || !e.key.startsWith("Arrow")) return;
    e.preventDefault();
    const moved = { ...pos, [wid]: nudge(cur, e.key, e.shiftKey) };
    // the compactor resolves collisions the same way as dragging
    commit(toPositions(verticalCompactor.compact(widgetsToLayout(Object.entries(moved).map(([i, p]) => ({ id: i, ...p }))), COLS)));
  };

  const saveWidget = async (d: WidgetDraft) => {
    const editing = widgetDlg?.widget;
    await saver.flush();
    if (editing) await dashboards.updateWidget(id, editing.id, draftToPayload(d, editing.config));
    else await dashboards.addWidget(id, newWidgetPayload(d, Object.values(pos)));
    setWidgetDlg(null);
    await reload();
  };

  const removeWidget = async (wid: string) => {
    try { await saver.flush(); await dashboards.removeWidget(id, wid); await reload(); } catch (e) { toast((e as Error).message, "error"); }
  };

  const rename = async (title: string) => {
    try {
      const updated = await dashboards.rename(id, title);
      setDoc((d) => (d ? applyRenamed(d, updated ?? { title }) : d));
    } catch (e) {
      // Core sem a rota PATCH: erro claro em vez de falha muda.
      if (e instanceof DashboardApiError && (e.status === 404 || e.status === 405)) throw new Error(t("dashboards.rename.unsupported"));
      throw e;
    }
  };

  const setRefresh = async (v: string) => {
    const prev = doc?.refresh;
    setDoc((d) => (d ? { ...d, refresh: v } : d));
    try { await dashboards.setRefresh(id, v); }
    catch (e) {
      setDoc((d) => (d ? { ...d, refresh: prev } : d));
      toast(t("dashboards.refresh.saveErr", { msg: (e as Error).message }), "error");
    }
  };

  // 429 (repeated within < 5 s) arrives with the message in PT-BR in detail: shown as received.
  const refreshNow = async () => {
    setRefreshBusy(true);
    try { await saver.flush(); await dashboards.refreshNow(id); toast(t("dashboards.refresh.done")); await reload(); }
    catch (e) { toast(t("dashboards.refresh.err", { msg: (e as Error).message }), "error"); }
    finally { setRefreshBusy(false); }
  };

  const switchMode = async (m: "edit" | "preview") => {
    if (m === "preview") await reload();
    setMode(m);
  };

  const byId = useMemo(() => new Map((snap?.widgets ?? []).map((w) => [w.id, w])), [snap]);
  const itemOf = (w: EditorWidget): SnapshotWidget => byId.get(w.id) ?? {
    id: w.id, type: w.type, title: String(w.config.title ?? w.id), x: w.x, y: w.y, w: w.w, h: w.h, data: null,
  };

  if (!doc) {
    return (
      <div className="de">
        <header className="de-head"><Button variant="ghost" size="compact" onClick={onBack}><ArrowLeft size={14} /> {t("dashboards.back")}</Button></header>
        {error ? <p className="de-err" role="alert">{error}</p> : <p className="de-note">{t("dashboards.loading")}</p>}
      </div>
    );
  }

  const widgets = applyPositions(doc.widgets, pos);
  const pending = derivePendingApproval(status);
  return (
    <div className="de">
      <header className="de-head">
        <Button variant="ghost" size="compact" onClick={() => { void saver.flush().then(onBack); }}><ArrowLeft size={14} /> {t("dashboards.back")}</Button>
        <EditableTitle title={doc.title} onSave={rename} />
        <span className={`de-badge is-${doc.access.mode}`}>{t(`dashboards.access.${doc.access.mode}` as never)}</span>
        <div className="de-actions">
          <div className="de-seg" role="group" aria-label={t("dashboards.editor.mode")}>
            <button type="button" className={mode === "edit" ? "is-on" : ""} aria-pressed={mode === "edit"} onClick={() => void switchMode("edit")}><Pencil size={12} /> {t("dashboards.editor.edit")}</button>
            <button type="button" className={mode === "preview" ? "is-on" : ""} aria-pressed={mode === "preview"} onClick={() => void switchMode("preview")}><Eye size={12} /> {t("dashboards.editor.preview")}</button>
          </div>
          {mode === "edit" && <>
            <Button size="compact" onClick={() => setWidgetDlg({ widget: null })}><Plus size={13} /> {t("dashboards.editor.addWidget")}</Button>
            <Button size="compact" onClick={() => setImportOpen(true)}><Download size={13} /> {t("dashboards.editor.import")}</Button>
          </>}
          {!isStandalone() && <Button variant="primary" size="compact" onClick={() => setPublishOpen(true)}><Share2 size={13} /> {t("dashboards.editor.publish")}</Button>}
          <button type="button" className={`de-icon-btn${chatOpen ? " is-on" : ""}`} aria-pressed={chatOpen} aria-label={t("dashboards.chat.toggle")} title={t("dashboards.chat.toggle")} onClick={() => setChatOpen((v) => !v)}><MessageSquare size={14} /></button>
        </div>
      </header>
      {pending && <ApprovalBanner id={id} pending={pending} onApproved={() => void reload()} />}
      {error && <p className="de-err de-banner" role="alert">{error}</p>}
      <div className="de-refresh">
        <label htmlFor="de-refresh-sel">{t("dashboards.refresh.label")}</label>
        <select id="de-refresh-sel" className="input" value={normDashboardRefresh(doc.refresh)} aria-describedby="de-refresh-hint" onChange={(e) => void setRefresh(e.target.value)}>
          {REFRESH_VALUES.map((v) => <option key={v} value={v}>{t(refreshKey(v) as never)}</option>)}
        </select>
        <small id="de-refresh-hint" className="de-note">{t("dashboards.refresh.hint")}</small>
        <Button size="compact" loading={refreshBusy} title={t("dashboards.refresh.nowTitle")} onClick={() => void refreshNow()}><RefreshCw size={13} /> {t("dashboards.refresh.now")}</Button>
      </div>
      {mode === "edit" && <p className="de-hint">{t("dashboards.editor.hint")}</p>}
      <div className="de-body">
        <div className="de-canvas" ref={setCanvas}>
          {widgets.length === 0 && <p className="de-note de-empty">{t("dashboards.editor.empty")}</p>}
          {mode === "preview" && snap && (
            <div className="dash-brand-scope" style={brandingToCssVars(snap.branding) as React.CSSProperties}>
              <div className={`dash-screen${snap.branding?.colors?.primary ? " is-branded" : ""}`}>
                <DashboardGrid widgets={snap.widgets} />
              </div>
            </div>
          )}
          {mode === "edit" && mounted && (
            <ReactGridLayout
              width={width}
              layout={widgetsToLayout(widgets)}
              gridConfig={{ cols: COLS, rowHeight: ROW_H, margin: [GAP, GAP], containerPadding: [0, 0] }}
              dragConfig={{ enabled: true, handle: ".de-item-head", cancel: ".de-nodrag" }}
              resizeConfig={{ enabled: true, handles: ["se"] }}
              compactor={verticalCompactor}
              onDragStop={onLayoutStop}
              onResizeStop={onLayoutStop}
            >
              {widgets.map((w) => {
                const item = itemOf(w);
                const title = item.title || w.id;
                return (
                  <div key={w.id} className="dash-widget de-item">
                    <div
                      className="de-item-head" tabIndex={0} role="group"
                      aria-label={t("dashboards.editor.itemAria", { title })}
                      onKeyDown={(e) => onItemKey(w.id, e)}
                    >
                      <GripVertical size={13} aria-hidden className="de-grip" />
                      <span className="de-item-title">{title}</span>
                      <span className="de-item-type">{t(`dashboards.type.${w.type}` as never)}</span>
                      <button type="button" className="de-icon-btn de-nodrag" aria-label={t("dashboards.editor.editWidget", { title })} title={t("dashboards.editor.editWidget", { title })} onClick={() => setWidgetDlg({ widget: doc.widgets.find((x) => x.id === w.id) ?? null })}><Pencil size={12} /></button>
                      <button type="button" className="de-icon-btn de-nodrag" aria-label={t("dashboards.editor.removeWidget", { title })} title={t("dashboards.editor.removeWidget", { title })} onClick={() => setRemoving(w.id)}><Trash2 size={12} /></button>
                    </div>
                    <div className="dash-widget-body"><WidgetContent widget={{ ...item, ...pos[w.id] }} /></div>
                  </div>
                );
              })}
            </ReactGridLayout>
          )}
        </div>
        {chatOpen && <EditorChat doc={doc} onChanged={() => void reload()} />}
      </div>

      <WidgetDialog open={!!widgetDlg} initial={widgetDlg?.widget ?? null} dashboardRefresh={normDashboardRefresh(doc.refresh)} onSave={saveWidget} onClose={() => setWidgetDlg(null)} />
      <ImportWidgetDialog open={importOpen} dashboardId={id} onClose={() => setImportOpen(false)} onImported={() => { setImportOpen(false); void reload(); }} />
      <PublishDialog open={publishOpen} doc={doc} status={status} onChanged={() => void reload()} onClose={() => setPublishOpen(false)} />
      <ConfirmDialog
        open={!!removing} destructive
        title={t("dashboards.editor.removeTitle")} message={t("dashboards.editor.removeMsg")} confirmLabel={t("common.delete")}
        onClose={() => setRemoving(null)}
        onConfirm={() => { if (removing) void removeWidget(removing); }}
      />
    </div>
  );
}
