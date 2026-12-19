// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import { RichMarkdown } from "../../markdown/RichMarkdown";
import { getVizComponent, TableViz, type VizType, type VizConfig } from "../../apps/widgets/viz";
import "../../apps/widgets/widgets.css";
import EmptyViz from "../../apps/widgets/viz/EmptyViz";
import { fmtDateTime, useT } from "../../../i18n";
import type { SnapshotWidget } from "../model";
import { normalizeViz } from "../vizAdapter";
import { nextIndex, parseSlides, prevIndex, preserveIndex, progressFraction, slideDuration, tick, titleSizeClass } from "../slidesModel";

type D = Record<string, unknown>;
const CHARTS = new Set(["kpi", "bar", "line", "area", "pie", "donut", "table"]);
const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const str = (v: unknown): string => (v == null ? "" : String(v));

/** Usable height of the card body (charts get a fixed `height` in px). */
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
  // Image data URIs only: never an external URL coming from the snapshot.
  if (!/^data:image\/(png|jpe?g|gif|webp|avif);base64,/i.test(uri)) return null;
  return <img className="dash-img" src={uri} alt={str(data.alt)} />;
}

const TICK_MS = 100;
const isTvMode = () => new URLSearchParams(window.location.search).get("tv") === "1";

/**
 * Slideshow of a .md: one slide per heading (the core already sliced it and computed `duration`).
 * Auto-advances by slide time; pauses on mouse/space; keeps the slide when a new snapshot arrives.
 */
function Slides({ data }: { data: D }) {
  const { t } = useT();
  const slides = useMemo(() => parseSlides(data.slides), [data.slides]);
  const n = slides.length;
  const tv = useMemo(isTvMode, []);
  const interval = data.interval;
  const [st, setSt] = useState({ idx: 0, elapsed: 0 });
  const [prev, setPrev] = useState(slides);
  const [userPaused, setUserPaused] = useState(false);
  const [hover, setHover] = useState(false);
  const [bodyRef, bodyH] = useBodyHeight();

  // New snapshot: stay on the same slide (stable id); if it vanished, go to the nearest.
  if (prev !== slides) {
    const ni = preserveIndex(prev, st.idx, slides);
    setPrev(slides);
    setSt({ idx: ni, elapsed: prev[st.idx]?.id === slides[ni]?.id ? st.elapsed : 0 });
  }

  const idx = Math.min(st.idx, Math.max(0, n - 1));
  const slide = slides[idx];
  const dur = slide ? slideDuration(slide, interval, tv) : 0;
  const paused = !tv && (userPaused || hover);

  useEffect(() => {
    if (dur <= 0 || paused || n < 2) return;
    const h = window.setInterval(() => setSt((s) => tick(s, TICK_MS, dur, n, false)), TICK_MS);
    return () => window.clearInterval(h);
  }, [dur, paused, n]);

  const go = (i: number) => setSt({ idx: i, elapsed: 0 });
  const onKey = (e: React.KeyboardEvent) => {
    if (tv) return;
    if (e.key === "ArrowRight") { e.preventDefault(); go(nextIndex(idx, n)); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); go(prevIndex(idx, n)); }
    else if (e.key === " ") { e.preventDefault(); setUserPaused((p) => !p); }
  };

  if (!slide) return <EmptyViz height={80} label={t("dashboards.slides.empty")} />;
  const fill = slide.kind !== "text";
  const title = slide.level > 0 && !slide.blocks ? slide.title : "";
  return (
    <div className={`dash-slides${tv ? " is-tv" : ""}`} tabIndex={tv ? undefined : 0} onKeyDown={onKey}
      onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}
      role="region" aria-roledescription="carousel" aria-label={t("dashboards.slides.label")}>
      <div ref={bodyRef} className="dash-slide-stage" style={{ "--slide-h": `${bodyH}px` } as React.CSSProperties}>
      <div key={slide.id} className={`dash-slide${slide.kind === "chart" ? " is-chart" : ""}`}>
        {title && (
          <h3 className={`dash-slide-title ${titleSizeClass(slide.level)}`}>
            {title}{slide.parts > 1 && <small>{slide.part}/{slide.parts}</small>}
          </h3>
        )}
        <div className={`dash-slide-body ${fill ? "is-fill" : "dash-scroll"}`}>
          {slide.blocks ? (
            <div className="dash-slide-blocks">
              {slide.blocks.map((b, i) => (
                <section key={i} className="dash-slide-block" style={{ flexGrow: b.paragraphs }}>
                  {b.title && <h4>{b.title}</h4>}
                  <RichMarkdown text={b.markdown} />
                </section>
              ))}
            </div>
          ) : (
            <RichMarkdown text={slide.markdown} />
          )}
        </div>
      </div>
      </div>
      {n > 1 && !tv && (
        <div className="dash-slides-bar">
          <button type="button" className="dash-icon" onClick={() => go(prevIndex(idx, n))} aria-label={t("dashboards.slides.prev")}><ChevronLeft size={14} /></button>
          {n <= 12 && (
            <div className="dash-slides-dots">
              {slides.map((s, i) => (
                <button type="button" key={s.id} className={i === idx ? "is-on" : undefined} onClick={() => go(i)}
                  aria-label={t("dashboards.slides.goto", { n: i + 1 })} aria-current={i === idx} />
              ))}
            </div>
          )}
          <button type="button" className="dash-icon" onClick={() => go(nextIndex(idx, n))} aria-label={t("dashboards.slides.next")}><ChevronRight size={14} /></button>
          {dur > 0 && (
            <button type="button" className="dash-icon" onClick={() => setUserPaused((p) => !p)}
              aria-label={t(userPaused ? "dashboards.slides.play" : "dashboards.slides.pause")} aria-pressed={userPaused}>
              {userPaused ? <Play size={12} /> : <Pause size={12} />}
            </button>
          )}
          <span className="dash-slides-count" title={data.truncated ? t("dashboards.slides.truncated") : undefined}>
            {idx + 1}/{n}{data.truncated ? "+" : ""}
          </span>
        </div>
      )}
      {n > 1 && tv && <span className="dash-slides-count is-tv">{idx + 1}/{n}</span>}
      {dur > 0 && n > 1 && (
        <div className={`dash-slides-prog${paused ? " is-paused" : ""}`}>
          <i style={{ transform: `scaleX(${progressFraction(dur, st.elapsed)})` }} />
        </div>
      )}
    </div>
  );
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
    case "slides":
      return <Slides data={d} />;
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
