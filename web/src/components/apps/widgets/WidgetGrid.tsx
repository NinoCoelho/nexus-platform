import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  BarChart3, LineChart, AreaChart, PieChart, Donut, Table2, Hash, Box,
  RefreshCw, Plus, Sparkles, Settings2, Pencil, X, Loader2,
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
  if (!iso) return "Nunca executado";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Nunca executado";
  const hours = Math.floor((Date.now() - d.getTime()) / (60 * 60 * 1000));
  if (hours < 1) return "Atualizado agora há pouco";
  if (hours < 24) return `Atualizado há ${hours} h`;
  return `Atualizado há ${Math.floor(hours / 24)} d`;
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

export default function WidgetGrid({ folder, widgets, onAddWizard, onEdit, onRemove, onResize, onDesign, onSqlEdit, onAIFix }: Props) {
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
            [widget.id]: { result: s[widget.id]?.result ?? null, status: "failed", error: (e as Error).message },
          }));
          toast(`Não foi possível executar "${widget.title}": ${(e as Error).message}`, "error");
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
              ? `Executando — ${queueLength} ${queueLength === 1 ? "widget restante" : "widgets restantes"}`
              : "Executar a consulta de todos os widgets deste painel"
          }
        >
          <RefreshCw size={14} className={queueLength > 0 ? "aw-spin" : undefined} />
          {queueLength > 0 ? `Executando… (${queueLength})` : "Atualizar tudo"}
        </Button>
        <Button size="compact" onClick={onAddWizard} title="Descreva o que quer ver e deixe a IA montar">
          <Plus size={14} /> Widget
        </Button>
      </div>

      {widgets.length === 0 ? (
        <div className="aw-hint">
          Nenhum widget ainda — clique em <strong>Widget</strong> para descrever um gráfico, tabela ou indicador.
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
                  <span className="aw-stale" title={w.last_refreshed_at ?? "Nunca"}>
                    {freshness(w.last_refreshed_at)}
                  </span>
                  <div className="aw-sizes" role="group" aria-label="Tamanho do widget">
                    {(["sm", "md", "lg"] as WidgetSize[]).map((s) => (
                      <button
                        key={s}
                        type="button"
                        className={`aw-size${size === s ? " is-active" : ""}`}
                        onClick={() => void onResize(w, s)}
                        title={`Tamanho ${s.toUpperCase()}`}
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
                      title={running ? "Executando…" : "Executar consulta"}
                      aria-label="Executar consulta"
                    >
                      {running ? <Loader2 size={14} className="aw-spin" /> : <RefreshCw size={14} />}
                    </button>
                    {onDesign && (
                      <button type="button" className="aw-icon-btn" onClick={() => onDesign(w)} title="Redesenhar com IA" aria-label="Redesenhar com IA">
                        <Sparkles size={14} />
                      </button>
                    )}
                    {onSqlEdit && (
                      <button type="button" className="aw-icon-btn" onClick={() => onSqlEdit(w)} title="Editar SQL" aria-label="Editar SQL">
                        <Settings2 size={14} />
                      </button>
                    )}
                    <button type="button" className="aw-icon-btn" onClick={() => onEdit(w)} title="Editar widget" aria-label="Editar widget">
                      <Pencil size={14} />
                    </button>
                    <button type="button" className="aw-icon-btn aw-icon-btn--danger" onClick={() => onRemove(w.id)} title="Remover widget" aria-label="Remover widget">
                      <X size={14} />
                    </button>
                  </div>
                </header>
                <div className="aw-body">
                  {failed ? (
                    <WidgetErrorCard
                      error={state.error ?? "Falha na execução da consulta"}
                      onRetry={() => enqueueExecute(w)}
                      onSqlEdit={onSqlEdit ? () => onSqlEdit(w) : undefined}
                      onAIFix={onAIFix ? () => onAIFix(w, state.error ?? "Falha na execução da consulta") : undefined}
                    />
                  ) : state.result && state.result.rows.length > 0 ? (
                    <WidgetVizRenderer vizType={w.viz_type} result={state.result} config={(w.viz_config as VizConfig) ?? {}} />
                  ) : state.result ? (
                    <div className="aw-hint">A consulta não retornou linhas.</div>
                  ) : running ? (
                    <div className="aw-hint">Executando pela primeira vez…</div>
                  ) : (
                    <div className="aw-hint">Ainda não executado — clique em atualizar.</div>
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
  const Component = getVizComponent(vizType as never);
  return (
    <Suspense fallback={<div className="aw-hint">Carregando gráfico…</div>}>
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
  return (
    <div className="aw-error">
      <div className="aw-error-msg">Algo deu errado com este widget.</div>
      <div className="aw-error-detail">{error}</div>
      <div className="aw-error-actions">
        <Button size="compact" variant="primary" onClick={onRetry} title="Executar a consulta novamente">
          <RefreshCw size={14} /> Tentar de novo
        </Button>
        {onSqlEdit && (
          <Button size="compact" onClick={onSqlEdit} title="Editar a consulta manualmente">
            <Settings2 size={14} /> Editar consulta
          </Button>
        )}
        {onAIFix && (
          <Button size="compact" onClick={onAIFix} title="Pedir à IA para corrigir a consulta">
            <Sparkles size={14} /> Pedir correção à IA
          </Button>
        )}
      </div>
    </div>
  );
}
