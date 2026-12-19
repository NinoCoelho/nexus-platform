// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  BarChart3, LineChart, AreaChart, PieChart, Donut, Table2, Hash, Box,
  RefreshCw, Plus, LayoutDashboard, Sparkles, Settings2, Pencil, X, Loader2,
  type LucideIcon,
} from "lucide-react";
import {
  executeWidget,
  fetchWidgetContent,
  type DashboardWidget,
  type WidgetQueryResult,
  type WidgetSize,
} from "../api/dashboard";
import { getVizComponent } from "./viz";
import type { VizConfig } from "./viz/types";
import { toast } from "../../ui";
import { Button } from "../../Button";
import { t, useT, errorMessage } from "../../../i18n";
import "./widgets.css";

interface Props {
  folder: string;
  widgets: DashboardWidget[];
  onAddWizard: () => void;
  onEdit: (widget: DashboardWidget) => void;
  onRemove: (widgetId: string) => void;
  onResize: (widget: DashboardWidget, size: WidgetSize) => void | Promise<void>;
  onDesign?: (widget: DashboardWidget) => void;
  onSqlEdit?: (widget: DashboardWidget) => void;
  onAIFix?: (widget: DashboardWidget, error: string) => void;
  /** Só passado quando o usuário tem can_dashboards. */
  onPublish?: (widget: DashboardWidget) => void;
}

const VIZ_DEFAULT_SIZE: Record<string, WidgetSize> = {
  bar: "md", line: "md", area: "md", pie: "md", donut: "md", table: "lg", kpi: "sm",
};

function effectiveSize(w: DashboardWidget): WidgetSize {
  return w.size ?? VIZ_DEFAULT_SIZE[w.viz_type] ?? "md";
}

type WidgetStatus = "idle" | "running" | "failed";

interface WidgetState {
  result: WidgetQueryResult | null;
  status: WidgetStatus;
  error?: string;
}

const VIZ_TYPE_ICON: Record<string, LucideIcon> = {
  bar: BarChart3, line: LineChart, area: AreaChart, pie: PieChart, donut: Donut, table: Table2, kpi: Hash,
};

function isoIsToday(iso: string | null): boolean {
  if (!iso) return false;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return false;
  const now = new Date();
  return (
    d.getUTCFullYear() === now.getUTCFullYear() &&
    d.getUTCMonth() === now.getUTCMonth() &&
    d.getUTCDate() === now.getUTCDate()
  );
}

function freshness(iso: string | null): string {
  if (!iso) return t("apps.widget.never");
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return t("apps.widget.never");
  const hours = Math.floor((Date.now() - d.getTime()) / (60 * 60 * 1000));
  if (hours < 1) return t("apps.widget.justNow");
  if (hours < 24) return t("apps.widget.hoursAgo", { n: hours });
  return t("apps.widget.daysAgo", { n: Math.floor(hours / 24) });
}

function parseWidgetContent(raw: string): WidgetQueryResult | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object" && Array.isArray(parsed.columns) && Array.isArray(parsed.rows)) {
      return parsed as WidgetQueryResult;
    }
  } catch { /* fall through */ }
  return null;
}

export default function WidgetGrid({ folder, widgets, onAddWizard, onEdit, onRemove, onResize, onDesign, onSqlEdit, onAIFix, onPublish }: Props) {
  const { t } = useT();
  const [states, setStates] = useState<Record<string, WidgetState>>({});
  const queueTail = useRef<Promise<void>>(Promise.resolve());
  const [queueLength, setQueueLength] = useState(0);
  const dailyFiredFor = useRef<string>("");
  const autoExecutedIds = useRef<Set<string>>(new Set());
  const widgetsRef = useRef(widgets);
  widgetsRef.current = widgets;

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const initial: Record<string, WidgetState> = {};
      for (const w of widgets) {
        try {
          const { content } = await fetchWidgetContent(folder, w.id);
          if (cancelled) return;
          initial[w.id] = { result: parseWidgetContent(content), status: "idle" };
        } catch {
          if (cancelled) return;
          initial[w.id] = { result: null, status: "idle" };
        }
      }
      if (!cancelled) setStates(initial);
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [folder, widgets.map((w) => w.id).join("|")]);

  const startExecute = useCallback((widget: DashboardWidget): Promise<void> => {
    setStates((s) => ({
      ...s,
      [widget.id]: { ...(s[widget.id] ?? { result: null }), status: "running", error: undefined },
    }));
    return new Promise<void>((resolve) => {
      void (async () => {
        try {
          const { result } = await executeWidget(folder, widget.id);
          if (result.error) {
            setStates((s) => ({ ...s, [widget.id]: { result: null, status: "failed", error: result.error } }));
          } else {
            setStates((s) => ({ ...s, [widget.id]: { result, status: "idle" } }));
          }
        } catch (e) {
          setStates((s) => ({
            ...s,
            [widget.id]: { result: s[widget.id]?.result ?? null, status: "failed", error: errorMessage(e) },
          }));
          toast(t("apps.widget.runFailed", { title: widget.title, error: errorMessage(e) }), "error");
        }
        resolve();
      })();
    });
  }, [folder]);

  const enqueueExecute = useCallback((widget: DashboardWidget): void => {
    setStates((s) => ({
      ...s,
      [widget.id]: { ...(s[widget.id] ?? { result: null }), status: "running", error: undefined },
    }));
    setQueueLength((n) => n + 1);
    queueTail.current = queueTail.current
      .catch(() => undefined)
      .then(() => startExecute(widget))
      .finally(() => setQueueLength((n) => Math.max(0, n - 1)));
  }, [startExecute]);

  useEffect(() => {
    const todayKey = new Date().toISOString().slice(0, 10);
    const fireKey = `${folder}|${todayKey}`;
    if (dailyFiredFor.current === fireKey) return;
    dailyFiredFor.current = fireKey;
    const stale = widgetsRef.current.filter((w) => w.refresh === "daily" && !isoIsToday(w.last_refreshed_at));
    for (const w of stale) enqueueExecute(w);
  }, [folder, enqueueExecute]);

  useEffect(() => {
    const widgetIds = new Set(widgets.map((w) => w.id));
    for (const id of autoExecutedIds.current) {
      if (!widgetIds.has(id)) autoExecutedIds.current.delete(id);
    }
    for (const w of widgets) {
      const st = states[w.id];
      if (!st || st.result !== null || st.status !== "idle") continue;
      if (autoExecutedIds.current.has(w.id)) continue;
      if (!w.query) continue;
      autoExecutedIds.current.add(w.id);
      enqueueExecute(w);
    }
  }, [states, widgets, enqueueExecute]);

  const refreshAll = useCallback(() => {
    for (const w of widgets) enqueueExecute(w);
  }, [widgets, enqueueExecute]);

  return (
    <div className="aw">
      <div className="aw-actions">
        <Button
          size="compact"
          onClick={refreshAll}
          disabled={widgets.length === 0 || queueLength > 0}
          title={
            queueLength > 0
              ? t("apps.widget.remaining", { n: queueLength })
              : t("apps.widget.refreshAllTitle")
          }
        >
          <RefreshCw size={14} className={queueLength > 0 ? "aw-spin" : undefined} />
          {queueLength > 0 ? t("apps.widget.runningN", { n: queueLength }) : t("apps.widget.refreshAll")}
        </Button>
        <Button size="compact" onClick={onAddWizard} title={t("apps.widget.addTitle")}>
          <Plus size={14} /> {t("apps.widget.add")}
        </Button>
      </div>

      {widgets.length === 0 ? (
        <div className="aw-hint">
          {(() => {
            const [pre, post] = t("apps.widget.empty", { name: "\u0000" }).split("\u0000");
            return <>{pre}<strong>{t("apps.widget.add")}</strong>{post}</>;
          })()}
        </div>
      ) : (
        <div className="aw-grid">
          {widgets.map((w) => {
            const state = states[w.id] ?? { result: null, status: "idle" as WidgetStatus };
            const running = state.status === "running";
            const failed = state.status === "failed";
            const size = effectiveSize(w);
            const Icon = VIZ_TYPE_ICON[w.viz_type] ?? Box;
            return (
              <article key={w.id} className={`aw-widget aw-widget--${w.viz_type} aw-widget--${size}`}>
                <header className="aw-head">
                  <Icon size={15} className="aw-head-icon" aria-hidden />
                  <h3 className="aw-title">{w.title}</h3>
                  <span className="aw-stale" title={w.last_refreshed_at ?? t("apps.widget.neverShort")}>
                    {freshness(w.last_refreshed_at)}
                  </span>
                  <div className="aw-sizes" role="group" aria-label={t("apps.widget.sizeGroup")}>
                    {(["sm", "md", "lg"] as WidgetSize[]).map((s) => (
                      <button
                        key={s}
                        type="button"
                        className={`aw-size${size === s ? " is-active" : ""}`}
                        onClick={() => void onResize(w, s)}
                        title={t("apps.widget.size", { size: s.toUpperCase() })}
                        aria-pressed={size === s}
                      >
                        {s.toUpperCase()}
                      </button>
                    ))}
                  </div>
                  <div className="aw-controls">
                    <button
                      type="button"
                      className="aw-icon-btn"
                      onClick={() => enqueueExecute(w)}
                      disabled={running}
                      title={running ? t("apps.widget.running") : t("apps.widget.run")}
                      aria-label={t("apps.widget.run")}
                    >
                      {running ? <Loader2 size={14} className="aw-spin" /> : <RefreshCw size={14} />}
                    </button>
                    {onDesign && (
                      <button type="button" className="aw-icon-btn" onClick={() => onDesign(w)} title={t("apps.widget.redesign")} aria-label={t("apps.widget.redesign")}>
                        <Sparkles size={14} />
                      </button>
                    )}
                    {onSqlEdit && (
                      <button type="button" className="aw-icon-btn" onClick={() => onSqlEdit(w)} title={t("apps.widget.editSql")} aria-label={t("apps.widget.editSql")}>
                        <Settings2 size={14} />
                      </button>
                    )}
                    {onPublish && (
                      <button type="button" className="aw-icon-btn" onClick={() => onPublish(w)} title={t("dashboards.pubw.action")} aria-label={t("dashboards.pubw.action")}>
                        <LayoutDashboard size={14} />
                      </button>
                    )}
                    <button type="button" className="aw-icon-btn" onClick={() => onEdit(w)} title={t("apps.widget.edit")} aria-label={t("apps.widget.edit")}>
                      <Pencil size={14} />
                    </button>
                    <button type="button" className="aw-icon-btn aw-icon-btn--danger" onClick={() => onRemove(w.id)} title={t("apps.widget.remove")} aria-label={t("apps.widget.remove")}>
                      <X size={14} />
                    </button>
                  </div>
                </header>
                <div className="aw-body">
                  {failed ? (
                    <WidgetErrorCard
                      error={state.error ?? t("apps.widget.queryFailed")}
                      onRetry={() => enqueueExecute(w)}
                      onSqlEdit={onSqlEdit ? () => onSqlEdit(w) : undefined}
                      onAIFix={onAIFix ? () => onAIFix(w, state.error ?? t("apps.widget.queryFailed")) : undefined}
                    />
                  ) : state.result && state.result.rows.length > 0 ? (
                    <WidgetVizRenderer vizType={w.viz_type} result={state.result} config={(w.viz_config as VizConfig) ?? {}} />
                  ) : state.result ? (
                    <div className="aw-hint">{t("apps.widget.noRows")}</div>
                  ) : running ? (
                    <div className="aw-hint">{t("apps.widget.firstRun")}</div>
                  ) : (
                    <div className="aw-hint">{t("apps.widget.notRun")}</div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}

function WidgetVizRenderer({ vizType, result, config }: { vizType: string; result: WidgetQueryResult; config: VizConfig }) {
  const { t } = useT();
  const Component = getVizComponent(vizType as never);
  return (
    <Suspense fallback={<div className="aw-hint">{t("common.chart.loading")}</div>}>
      <Component columns={result.columns} rows={result.rows} config={config} />
    </Suspense>
  );
}

interface ErrorCardProps {
  error: string;
  onRetry: () => void;
  onSqlEdit?: () => void;
  onAIFix?: () => void;
}

function WidgetErrorCard({ error, onRetry, onSqlEdit, onAIFix }: ErrorCardProps) {
  const { t } = useT();
  return (
    <div className="aw-error">
      <div className="aw-error-msg">{t("apps.widget.wentWrong")}</div>
      <div className="aw-error-detail">{error}</div>
      <div className="aw-error-actions">
        <Button size="compact" variant="primary" onClick={onRetry} title={t("apps.widget.rerun")}>
          <RefreshCw size={14} /> {t("common.retry")}
        </Button>
        {onSqlEdit && (
          <Button size="compact" onClick={onSqlEdit} title={t("apps.widget.editQueryTitle")}>
            <Settings2 size={14} /> {t("apps.widget.editQuery")}
          </Button>
        )}
        {onAIFix && (
          <Button size="compact" onClick={onAIFix} title={t("apps.widget.aiFixTitle")}>
            <Sparkles size={14} /> {t("apps.widget.aiFix")}
          </Button>
        )}
      </div>
    </div>
  );
}
