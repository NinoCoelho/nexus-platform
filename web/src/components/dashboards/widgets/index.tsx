import { Suspense, useEffect, useRef, useState } from "react";
import { RichMarkdown } from "../../markdown/RichMarkdown";
import { getVizComponent, TableViz, type VizType, type VizConfig } from "../../apps/widgets/viz";
import "../../apps/widgets/widgets.css";
import EmptyViz from "../../apps/widgets/viz/EmptyViz";
import { fmtDateTime, useT } from "../../../i18n";
import type { SnapshotWidget } from "../model";
import { normalizeViz } from "../vizAdapter";

type D = Record<string, unknown>;
const CHARTS = new Set(["kpi", "bar", "line", "area", "pie", "donut", "table"]);
const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const str = (v: unknown): string => (v == null ? "" : String(v));

/** Altura útil do corpo do cartão (os gráficos recebem `height` fixa em px). */
function useBodyHeight() {
  const ref = useRef<HTMLDivElement>(null);
  const [h, setH] = useState(240);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => setH(Math.max(80, Math.floor(el.clientHeight))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, h] as const;
}

function Chart({ type, data, title }: { type: VizType; data: D; title?: string }) {
  const [ref, h] = useBodyHeight();
  const Viz = getVizComponent(type);
  const { columns, rows, config } = normalizeViz(data, type);
  if (type === "kpi" && title) config.widget_title = title;
  return (
    <div ref={ref} className="dash-fill">
      <Suspense fallback={null}>
        <Viz columns={columns} rows={rows} config={config as VizConfig} height={h} />
      </Suspense>
    </div>
  );
}

function Grid({ columns, rows }: { columns: string[]; rows: Record<string, unknown>[] }) {
  return (
    <div className="dash-fill dash-scroll">
      <TableViz columns={columns.map((name) => ({ name, type: "string" }))} rows={rows} config={{}} />
    </div>
  );
}

function Kanban({ data }: { data: D }) {
  const lanes = arr<{ id: string; title: string; cards: { id: string; title: string; due?: string; labels?: string[] }[] }>(
    (data.board as D | undefined)?.lanes,
  );
  return (
    <div className="dash-kanban dash-scroll">
      {lanes.map((l, li) => (
        <div key={`${l.id}-${li}`} className="dash-lane">
          <div className="dash-lane-title">{l.title} <span>{l.cards.length}</span></div>
          {l.cards.map((c, ci) => (
            <div key={`${c.id}-${ci}`} className="dash-card">
              <div>{c.title}</div>
              {(c.due || c.labels?.length) && <small>{[c.due, ...(c.labels ?? [])].filter(Boolean).join(" · ")}</small>}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

function CalendarList({ data }: { data: D }) {
  const { t } = useT();
  const evs = arr<{ id: string; title: string; start: string; occurrence_start?: string; status?: string }>(data.events);
  if (!evs.length) return <EmptyViz height={80} label={t("dashboards.calendar.empty")} />;
  return (
    <ul className="dash-cal dash-scroll">
      {evs.map((e, i) => (
        <li key={`${e.id}-${i}`} className={e.status === "done" ? "is-done" : undefined}>
          <time>{fmtDateTime(e.occurrence_start ?? e.start)}</time>
          <span>{e.title}</span>
        </li>
      ))}
    </ul>
  );
}

function Image({ data }: { data: D }) {
  const uri = str(data.data_uri);
  // Só data URI de imagem: nunca URL externa vinda do snapshot.
  if (!/^data:image\/(png|jpe?g|gif|webp|avif);base64,/i.test(uri)) return null;
  return <img className="dash-img" src={uri} alt={str(data.alt)} />;
}

export function WidgetBody({ widget }: { widget: SnapshotWidget }) {
  const { t } = useT();
  const d = widget.data;
  if (!d) return <EmptyViz height={80} label={t("dashboards.widget.noData")} />;
  const type = widget.type;
  if (CHARTS.has(type)) return <Chart type={type as VizType} data={d} title={widget.title} />;
  switch (type) {
    case "csv":
      return <Grid columns={arr<string>(d.columns)} rows={arr(d.rows)} />;
    case "datatable": {
      const rows = arr<Record<string, unknown>>(d.rows);
      const fields = arr<{ name: string }>((d.schema as D | undefined)?.fields).map((f) => f.name);
      return <Grid columns={fields.length ? fields : Object.keys(rows[0] ?? {})} rows={rows} />;
    }
    case "note":
      return <div className="dash-fill dash-scroll dash-note"><RichMarkdown text={str(d.markdown)} /></div>;
    case "kanban":
      return <Kanban data={d} />;
    case "calendar":
      return <CalendarList data={d} />;
    case "text":
      return <p className="dash-text dash-scroll">{str(d.text)}</p>;
    case "image":
      return <Image data={d} />;
    default:
      return <EmptyViz height={80} label={t("dashboards.widget.unsupported")} />;
  }
}
