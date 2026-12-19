// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useRef } from "react";
import {
  forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY,
  type Simulation, type SimulationLinkDatum, type SimulationNodeDatum,
} from "d3-force";
import { useT } from "../../i18n";

export interface GNode { id: string; label: string; color: string; r: number }
export interface GEdge { source: string; target: string; label?: string }

type N = GNode & SimulationNodeDatum & { deg: number; phase: number };
type L = SimulationLinkDatum<N> & { curve: number };
type RGB = [number, number, number];
type View = { x: number; y: number; k: number };

const idOf = (v: string | number | N) => (typeof v === "object" ? v.id : String(v));
const hash = (s: string) => { let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0; return h; };
const rgba = (c: RGB, a: number) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
const mix = (c: RGB, w: RGB, f: number): RGB => [c[0] + (w[0] - c[0]) * f, c[1] + (w[1] - c[1]) * f, c[2] + (w[2] - c[2]) * f].map(Math.round) as RGB;

/** Qualquer cor CSS (inclui var(--token), oklch…) → RGB, via um canvas 1×1. */
function makeResolver(host: HTMLElement) {
  const px = document.createElement("canvas");
  px.width = px.height = 1;
  const g = px.getContext("2d", { willReadFrequently: true })!;
  const cache = new Map<string, RGB>();
  return (value: string): RGB => {
    const hit = cache.get(value);
    if (hit) return hit;
    const probe = document.createElement("span");
    probe.style.cssText = `display:none;color:${value}`;
    host.appendChild(probe);
    const computed = getComputedStyle(probe).color;
    probe.remove();
    g.clearRect(0, 0, 1, 1);
    g.fillStyle = "#888";
    g.fillStyle = computed || "#888";
    g.fillRect(0, 0, 1, 1);
    const d = g.getImageData(0, 0, 1, 1).data;
    const rgb: RGB = [d[0], d[1], d[2]];
    cache.set(value, rgb);
    return rgb;
  };
}

/** Grafo orgânico 2D (canvas): nós luminosos que respiram, arestas curvas finas,
 *  física suave, pan/zoom/arrastar e rótulos só onde importam. */
export default function OrganicGraph({
  nodes, edges, selectedId, onSelect,
}: {
  nodes: GNode[];
  edges: GEdge[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { t } = useT();
  const hostRef = useRef<HTMLDivElement>(null);
  const reduced = useMemo(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);
  const api = useRef<{ setData: (n: GNode[], e: GEdge[]) => void; select: (id: string | null) => void; fit: () => void } | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const selRef = useRef<string | null>(selectedId);
  selRef.current = selectedId;

  useEffect(() => {
    const host = hostRef.current!;
    const canvas = document.createElement("canvas");
    host.appendChild(canvas);
    const ctx = canvas.getContext("2d")!;
    const resolve = makeResolver(host);
    let colors: { fg: RGB; bg: RGB; edge: RGB; hot: RGB } = { fg: [0, 0, 0], bg: [255, 255, 255], edge: [150, 150, 150], hot: [40, 120, 110] };
    const loadColors = () => {
      colors = { fg: resolve("var(--text)"), bg: resolve("var(--bg)"), edge: resolve("var(--border-strong)"), hot: resolve("var(--accent)") };
    };
    loadColors();

    const fontFamily = getComputedStyle(host).fontFamily || "system-ui, sans-serif";
    let W = 1, H = 1, dpr = 1;
    const view: View = { x: 0, y: 0, k: 1 };
    let goal: View | null = null;
    let nodes: N[] = [];
    let links: L[] = [];
    let byId = new Map<string, N>();
    let neigh = new Set<string>();
    let hubs = new Set<string>();
    let hover: N | null = null;
    let dirty = true;
    let fitTimer = 0;

    const sim: Simulation<N, L> = forceSimulation<N, L>()
      .alphaDecay(0.03).velocityDecay(0.35)
      .force("charge", forceManyBody<N>().strength((n) => -(50 + n.r * 7)).distanceMax(300))
      .force("collide", forceCollide<N>().radius((n) => n.r * 0.7 + 7).strength(0.8))
      .force("x", forceX<N>(0).strength(0.045))
      .force("y", forceY<N>(0).strength(0.045))
      .on("tick", () => { dirty = true; });

    const resize = () => {
      dpr = Math.min(2, window.devicePixelRatio || 1);
      W = Math.max(1, host.clientWidth); H = Math.max(1, host.clientHeight);
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
      canvas.style.width = `${W}px`; canvas.style.height = `${H}px`;
      dirty = true;
    };
    resize();
    view.x = W / 2; view.y = H / 2;
    const ro = new ResizeObserver(resize);
    ro.observe(host);
    const mo = new MutationObserver(() => { loadColors(); dirty = true; });
    mo.observe(document.documentElement, { attributes: true });

    const refreshNeighbors = () => {
      neigh = new Set();
      const s = selRef.current;
      if (!s) return;
      neigh.add(s);
      for (const l of links) {
        const a = idOf(l.source as N), b = idOf(l.target as N);
        if (a === s) neigh.add(b);
        if (b === s) neigh.add(a);
      }
    };

    /** Enquadra um conjunto de nós (ou todos) com folga. */
    const fitTo = (ids: Set<string> | null, animate = true) => {
      const set = nodes.filter((n) => n.x != null && n.y != null && (!ids || ids.has(n.id)));
      if (set.length === 0) return;
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const n of set) { x0 = Math.min(x0, n.x!); y0 = Math.min(y0, n.y!); x1 = Math.max(x1, n.x!); y1 = Math.max(y1, n.y!); }
      const pad = 90;
      const k = Math.max(0.25, Math.min(1.8, Math.min(W / (x1 - x0 + pad * 2), H / (y1 - y0 + pad * 2))));
      const g: View = { k, x: W / 2 - ((x0 + x1) / 2) * k, y: H / 2 - ((y0 + y1) / 2) * k };
      if (animate && !reduced) goal = g; else { Object.assign(view, g); goal = null; dirty = true; }
    };

    api.current = {
      setData(ns, es) {
        const prev = byId;
        const adj = new Map<string, string[]>();
        for (const e of es) {
          (adj.get(e.source) ?? adj.set(e.source, []).get(e.source)!).push(e.target);
          (adj.get(e.target) ?? adj.set(e.target, []).get(e.target)!).push(e.source);
        }
        nodes = ns.map((n) => {
          const old = prev.get(n.id);
          const nb = (adj.get(n.id) ?? []).map((i) => prev.get(i)).find((p) => p?.x != null);
          const jitter = () => (Math.random() - 0.5) * 30;
          return {
            ...n, deg: adj.get(n.id)?.length ?? 0, phase: (hash(n.id) % 628) / 100,
            x: old?.x ?? (nb ? nb.x! + jitter() : jitter() * 6), y: old?.y ?? (nb ? nb.y! + jitter() : jitter() * 6),
          };
        });
        byId = new Map(nodes.map((n) => [n.id, n]));
        links = es.filter((e) => byId.has(e.source) && byId.has(e.target))
          .map((e) => ({ source: e.source, target: e.target, curve: ((hash(e.source + e.target) % 2) ? 1 : -1) * (0.1 + (hash(e.target + e.source) % 10) / 100) }));
        hubs = new Set([...nodes].sort((a, b) => b.deg - a.deg).slice(0, 8).filter((n) => n.deg > 2).map((n) => n.id));
        sim.nodes(nodes);
        sim.force("link", forceLink<N, L>(links).id((n) => n.id)
          .distance((l) => 40 + Math.min(46, ((l.source as N).deg + (l.target as N).deg) * 1.4)).strength(0.35));
        sim.alpha(0.9).restart();
        refreshNeighbors();
        window.clearTimeout(fitTimer);
        fitTimer = window.setTimeout(() => { if (!selRef.current) fitTo(null); }, 900);
        dirty = true;
      },
      select(id) {
        refreshNeighbors();
        window.clearTimeout(fitTimer);
        if (id) {
          fitTo(neigh);
          fitTimer = window.setTimeout(() => fitTo(neigh), 900);
        }
        dirty = true;
      },
      fit: () => fitTo(null),
    };

    // ---- interação --------------------------------------------------------
    const toWorld = (px: number, py: number) => ({ x: (px - view.x) / view.k, y: (py - view.y) / view.k });
    const radius = (n: N) => Math.max(3.5, n.r * 0.7);
    const pick = (px: number, py: number): N | null => {
      const w = toWorld(px, py);
      let best: N | null = null, bd = Infinity;
      for (const n of nodes) {
        const d = Math.hypot((n.x ?? 0) - w.x, (n.y ?? 0) - w.y);
        if (d <= radius(n) + 5 / view.k && d < bd) { best = n; bd = d; }
      }
      return best;
    };
    let drag: { node: N | null; sx: number; sy: number; vx: number; vy: number; moved: number } | null = null;
    const pos = (e: PointerEvent | WheelEvent) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };

    const down = (e: PointerEvent) => {
      const p = pos(e);
      canvas.setPointerCapture(e.pointerId);
      const node = pick(p.x, p.y);
      goal = null;
      drag = { node, sx: p.x, sy: p.y, vx: view.x, vy: view.y, moved: 0 };
      if (node) { node.fx = node.x; node.fy = node.y; sim.alphaTarget(0.25).restart(); }
    };
    const move = (e: PointerEvent) => {
      const p = pos(e);
      if (!drag) {
        const h = pick(p.x, p.y);
        if (h !== hover) { hover = h; canvas.style.cursor = h ? "pointer" : "grab"; dirty = true; }
        return;
      }
      drag.moved = Math.max(drag.moved, Math.hypot(p.x - drag.sx, p.y - drag.sy));
      if (drag.node) { const w = toWorld(p.x, p.y); drag.node.fx = w.x; drag.node.fy = w.y; }
      else { view.x = drag.vx + p.x - drag.sx; view.y = drag.vy + p.y - drag.sy; dirty = true; }
    };
    const up = () => {
      if (!drag) return;
      if (drag.node) {
        drag.node.fx = null; drag.node.fy = null; sim.alphaTarget(0);
        if (drag.moved < 5) onSelectRef.current(drag.node.id);
      }
      drag = null;
    };
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const p = pos(e);
      const k = Math.max(0.2, Math.min(5, view.k * Math.exp(-e.deltaY * 0.0015)));
      const w = toWorld(p.x, p.y);
      view.k = k; view.x = p.x - w.x * k; view.y = p.y - w.y * k;
      goal = null; dirty = true;
    };
    canvas.style.cursor = "grab";
    canvas.addEventListener("pointerdown", down);
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("pointercancel", up);
    canvas.addEventListener("wheel", wheel, { passive: false });

    // ---- desenho ----------------------------------------------------------
    const draw = (time: number) => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.translate(view.x, view.y);
      ctx.scale(view.k, view.k);
      const sel = selRef.current;
      const k = view.k;
      const white: RGB = [255, 255, 255];

      ctx.lineCap = "round";
      for (const l of links) {
        const s = l.source as N, t2 = l.target as N;
        if (s.x == null || t2.x == null) continue;
        const hot = !!sel && (s.id === sel || t2.id === sel);
        const faded = !!sel && !hot;
        const mx = (s.x + t2.x) / 2 - (t2.y! - s.y!) * l.curve;
        const my = (s.y! + t2.y!) / 2 + (t2.x - s.x) * l.curve;
        ctx.beginPath();
        ctx.moveTo(s.x, s.y!);
        ctx.quadraticCurveTo(mx, my, t2.x, t2.y!);
        if (hot) {
          const g = ctx.createLinearGradient(s.x, s.y!, t2.x, t2.y!);
          g.addColorStop(0, rgba(resolve(s.color), 0.9)); g.addColorStop(1, rgba(resolve(t2.color), 0.9));
          ctx.strokeStyle = g; ctx.lineWidth = 1.6 / Math.sqrt(k);
        } else {
          ctx.strokeStyle = rgba(colors.edge, faded ? 0.1 : 0.38); ctx.lineWidth = 0.9 / Math.sqrt(k);
        }
        ctx.stroke();
      }

      const breathe = !reduced;
      for (const n of nodes) {
        if (n.x == null || n.y == null) continue;
        const col = resolve(n.color);
        const dim = !!sel && !neigh.has(n.id);
        const isSel = n.id === sel, isHover = hover === n;
        const rr = radius(n) * (1 + (breathe ? 0.05 * Math.sin(time / 900 + n.phase) : 0)) * (isSel ? 1.25 : 1);
        ctx.globalAlpha = dim ? 0.22 : 1;
        const glow = ctx.createRadialGradient(n.x, n.y, rr * 0.4, n.x, n.y, rr * (isSel || isHover ? 4 : 3));
        glow.addColorStop(0, rgba(col, isSel ? 0.5 : 0.3)); glow.addColorStop(1, rgba(col, 0));
        ctx.fillStyle = glow;
        ctx.beginPath(); ctx.arc(n.x, n.y, rr * (isSel || isHover ? 4 : 3), 0, Math.PI * 2); ctx.fill();
        const body = ctx.createRadialGradient(n.x - rr * 0.35, n.y - rr * 0.4, rr * 0.1, n.x, n.y, rr);
        body.addColorStop(0, rgba(mix(col, white, 0.55), 1)); body.addColorStop(1, rgba(col, 1));
        ctx.fillStyle = body;
        ctx.beginPath(); ctx.arc(n.x, n.y, rr, 0, Math.PI * 2); ctx.fill();
        if (isSel) {
          ctx.strokeStyle = rgba(colors.hot, 0.9); ctx.lineWidth = 1.5 / k;
          ctx.beginPath(); ctx.arc(n.x, n.y, rr + 4 / k + 2, 0, Math.PI * 2); ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;

      // Rótulos: sempre os importantes; o resto conforme o zoom.
      const px = 12 / k;
      ctx.font = `500 ${px}px ${fontFamily}`;
      ctx.textAlign = "center"; ctx.textBaseline = "top";
      ctx.lineJoin = "round"; ctx.lineWidth = 3.5 / k;
      const many = nodes.length > 30;
      for (const n of nodes) {
        if (n.x == null || n.y == null) continue;
        const important = n.id === sel || hover === n;
        const show = important || (sel ? neigh.has(n.id) && k > 0.55 : (hubs.has(n.id) && k > 0.5) || !many || k > 1.7) || (many && k > 2.4);
        if (!show) continue;
        const dim = !!sel && !neigh.has(n.id);
        ctx.globalAlpha = dim ? 0.3 : 1;
        const y = n.y + radius(n) + 5 / k;
        ctx.strokeStyle = rgba(colors.bg, 0.92);
        ctx.strokeText(n.label, n.x, y);
        ctx.fillStyle = rgba(colors.fg, important ? 1 : 0.78);
        ctx.fillText(n.label, n.x, y);
      }
      ctx.globalAlpha = 1;
    };

    let raf = 0;
    const loop = (time: number) => {
      if (goal) {
        const f = 0.12;
        view.x += (goal.x - view.x) * f; view.y += (goal.y - view.y) * f; view.k += (goal.k - view.k) * f;
        if (Math.abs(goal.x - view.x) + Math.abs(goal.y - view.y) < 0.5 && Math.abs(goal.k - view.k) < 0.002) goal = null;
        dirty = true;
      }
      if (!reduced || dirty) { draw(time); dirty = false; }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);

    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(fitTimer);
      sim.stop();
      ro.disconnect(); mo.disconnect();
      canvas.removeEventListener("wheel", wheel);
      canvas.remove();
      api.current = null;
    };
  }, [reduced]);

  const dataKey = useMemo(() => nodes.map((n) => n.id).join("|") + "#" + edges.length, [nodes, edges]);
  useEffect(() => { api.current?.setData(nodes, edges); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [dataKey]);
  useEffect(() => { api.current?.select(selectedId); }, [selectedId, dataKey]);

  return (
    <div className="gv-canvas gv-canvas3d" role="img" aria-label={t("mind.graph.aria")}>
      <div ref={hostRef} className="gv-3d-host" />
      <div className="gv-zoom">
        <button className="btn btn-ghost compact" onClick={() => api.current?.fit()} aria-label="centralizar">◎</button>
      </div>
    </div>
  );
}
