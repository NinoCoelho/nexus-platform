import { useEffect, useMemo, useRef, useState } from "react";
import { createSim, type Sim } from "./forceLayout";
import { useT } from "../../i18n";

export interface GNode { id: string; label: string; color: string; r: number }
export interface GEdge { source: string; target: string; label?: string }

/** Grafo em SVG: simulação de forças própria, pan (arrastar fundo), zoom (roda) e arrastar nós. */
export default function ForceGraph({
  nodes, edges, selectedId, onSelect,
}: {
  nodes: GNode[];
  edges: GEdge[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { t } = useT();
  const wrapRef = useRef<HTMLDivElement>(null);
  const simRef = useRef<Sim | null>(null);
  const posRef = useRef(new Map<string, { x: number; y: number }>());
  const [, setTick] = useState(0);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const viewRef = useRef(view);
  viewRef.current = view;
  const [hover, setHover] = useState<string | null>(null);
  const drag = useRef<{ kind: "pan" | "node"; id?: string; sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);
  const rafRef = useRef(0);

  const idKey = useMemo(() => nodes.map((n) => n.id).join("|"), [nodes]);

  const run = () => {
    cancelAnimationFrame(rafRef.current);
    const loop = () => {
      const sim = simRef.current;
      if (!sim) return;
      const alive = sim.step();
      for (const nd of sim.nodes) posRef.current.set(nd.id, { x: nd.x, y: nd.y });
      setTick((t) => t + 1);
      if (alive) rafRef.current = requestAnimationFrame(loop);
    };
    rafRef.current = requestAnimationFrame(loop);
  };

  useEffect(() => {
    simRef.current = createSim(nodes.map((n) => n.id), edges, posRef.current);
    run();
    return () => cancelAnimationFrame(rafRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idKey, edges]);

  useEffect(() => { setView({ x: 0, y: 0, k: 1 }); }, [idKey]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      setView((v) => ({ ...v, k: Math.min(4, Math.max(0.25, v.k * (e.deltaY < 0 ? 1.12 : 1 / 1.12))) }));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const toWorld = (cx: number, cy: number) => {
    const r = wrapRef.current!.getBoundingClientRect();
    const v = viewRef.current;
    return { x: (cx - r.left - r.width / 2 - v.x) / v.k, y: (cy - r.top - r.height / 2 - v.y) / v.k };
  };

  const onDown = (e: React.PointerEvent, id?: string) => {
    e.stopPropagation();
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    drag.current = id
      ? { kind: "node", id, sx: e.clientX, sy: e.clientY, ox: 0, oy: 0, moved: false }
      : { kind: "pan", sx: e.clientX, sy: e.clientY, ox: view.x, oy: view.y, moved: false };
  };
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    if (Math.abs(e.clientX - d.sx) + Math.abs(e.clientY - d.sy) > 3) d.moved = true;
    if (d.kind === "pan") setView((v) => ({ ...v, x: d.ox + e.clientX - d.sx, y: d.oy + e.clientY - d.sy }));
    else if (d.moved) {
      const nd = simRef.current?.nodes.find((n) => n.id === d.id);
      if (nd) {
        const w = toWorld(e.clientX, e.clientY);
        nd.x = w.x; nd.y = w.y; nd.fixed = true;
        simRef.current?.reheat();
        run();
      }
    }
  };
  const onUp = () => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (d.kind === "node") {
      const nd = simRef.current?.nodes.find((n) => n.id === d.id);
      if (nd) nd.fixed = false;
      if (!d.moved && d.id) onSelect(d.id);
    }
  };

  const showAll = nodes.length <= 70;
  return (
    <div className="gv-canvas" ref={wrapRef}>
      <svg width="100%" height="100%" onPointerDown={(e) => onDown(e)} onPointerMove={onMove} onPointerUp={onUp} role="img" aria-label={t("mind.graph.aria")}>
        <g transform={`translate(${(wrapRef.current?.clientWidth ?? 0) / 2 + view.x} ${(wrapRef.current?.clientHeight ?? 0) / 2 + view.y}) scale(${view.k})`}>
          {edges.map((ed, i) => {
            const a = posRef.current.get(ed.source), b = posRef.current.get(ed.target);
            if (!a || !b) return null;
            const hot = ed.source === selectedId || ed.target === selectedId;
            return (
              <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} className={`gv-edge ${hot ? "hot" : ""}`}>
                {ed.label && <title>{ed.label}</title>}
              </line>
            );
          })}
          {nodes.map((n) => {
            const p = posRef.current.get(n.id);
            if (!p) return null;
            const sel = n.id === selectedId;
            const label = showAll || sel || hover === n.id;
            return (
              <g key={n.id} transform={`translate(${p.x} ${p.y})`} className={`gv-node ${sel ? "sel" : ""}`}
                onPointerDown={(e) => onDown(e, n.id)} onPointerEnter={() => setHover(n.id)} onPointerLeave={() => setHover(null)}>
                <circle r={n.r} style={{ fill: n.color }} />
                {sel && <circle r={n.r + 4} className="gv-ring" />}
                {label && <text y={n.r + 12} textAnchor="middle">{n.label}</text>}
                <title>{n.label}</title>
              </g>
            );
          })}
        </g>
      </svg>
      <div className="gv-zoom">
        <button className="btn btn-ghost compact" onClick={() => setView((v) => ({ ...v, k: Math.min(4, v.k * 1.25) }))} aria-label="aproximar">+</button>
        <button className="btn btn-ghost compact" onClick={() => setView((v) => ({ ...v, k: Math.max(0.25, v.k / 1.25) }))} aria-label="afastar">−</button>
        <button className="btn btn-ghost compact" onClick={() => setView({ x: 0, y: 0, k: 1 })} aria-label="centralizar">◎</button>
      </div>
    </div>
  );
}
