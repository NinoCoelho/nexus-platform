import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import ForceGraph3DLib, { type ForceGraph3DInstance } from "3d-force-graph";
import { useT } from "../../i18n";

export interface GNode { id: string; label: string; color: string; r: number }
export interface GEdge { source: string; target: string; label?: string }

type ForceGraphInstance = ForceGraph3DInstance;
type N = GNode & { x?: number; y?: number; z?: number; hub?: boolean };
type L = { source: string | N; target: string | N; label?: string };

const idOf = (v: string | N) => (typeof v === "string" ? v : v.id);

/** Resolve `var(--token)` (ou qualquer cor CSS) para uma cor que o three entende. */
function resolveCss(host: HTMLElement, value: string): THREE.Color {
  const probe = document.createElement("span");
  probe.style.color = value;
  probe.style.display = "none";
  host.appendChild(probe);
  const rgb = getComputedStyle(probe).color;
  probe.remove();
  return new THREE.Color(rgb || "#888888");
}

/** Textura radial suave usada como halo/brilho atrás de cada esfera. */
function haloTexture(): THREE.Texture {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d")!;
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, "rgba(255,255,255,0.9)");
  grad.addColorStop(0.35, "rgba(255,255,255,0.25)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function labelSprite(text: string, fg: string, bg: string): THREE.Sprite {
  const pad = 8, fs = 28;
  const c = document.createElement("canvas");
  const g = c.getContext("2d")!;
  g.font = `600 ${fs}px sans-serif`;
  c.width = Math.ceil(g.measureText(text).width) + pad * 2;
  c.height = fs + pad * 2;
  g.font = `600 ${fs}px sans-serif`;
  g.textBaseline = "middle";
  g.lineWidth = 6;
  g.strokeStyle = bg;
  g.strokeText(text, pad, c.height / 2);
  g.fillStyle = fg;
  g.fillText(text, pad, c.height / 2);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
  const h = 7;
  sp.scale.set((c.width / c.height) * h, h, 1);
  return sp;
}

/** Grafo 3D (WebGL): esferas com halo, partículas fluindo nas arestas, órbita e foco animado no nó. */
export default function ForceGraph3D({
  nodes, edges, selectedId, onSelect,
}: {
  nodes: GNode[];
  edges: GEdge[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { t } = useT();
  const hostRef = useRef<HTMLDivElement>(null);
  const graphRef = useRef<ForceGraphInstance | null>(null);
  const dataRef = useRef<{ nodes: N[]; links: L[] }>({ nodes: [], links: [] });
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const [hover, setHover] = useState<string | null>(null);
  const [themeTick, setThemeTick] = useState(0);
  const reduced = useMemo(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);
  const idKey = useMemo(() => nodes.map((n) => n.id).join("|") + "#" + edges.length, [nodes, edges]);

  // Montagem: instância única, redimensionada pelo contêiner.
  useEffect(() => {
    const host = hostRef.current!;
    const g = new ForceGraph3DLib(host, { rendererConfig: { alpha: true, antialias: true } })
      .backgroundColor("rgba(0,0,0,0)")
      .showNavInfo(false)
      .nodeLabel(() => "")
      .nodeRelSize(1)
      .linkOpacity(0.5)
      .d3VelocityDecay(0.3)
      .onNodeClick((n) => onSelectRef.current((n as N).id))
      .onNodeHover((n) => setHover(n ? (n as N).id : null))
      .onBackgroundClick(() => undefined);
    g.width(host.clientWidth).height(host.clientHeight);
    const controls = g.controls() as unknown as { autoRotate: boolean; autoRotateSpeed: number };
    controls.autoRotate = !reduced;
    controls.autoRotateSpeed = 0.35;
    graphRef.current = g;

    const ro = new ResizeObserver(() => g.width(host.clientWidth).height(host.clientHeight));
    ro.observe(host);
    // Troca de tema: recalcula as cores resolvidas.
    const mo = new MutationObserver(() => setThemeTick((x) => x + 1));
    mo.observe(document.documentElement, { attributes: true });

    return () => {
      ro.disconnect();
      mo.disconnect();
      g.pauseAnimation();
      g.graphData({ nodes: [], links: [] });
      g.renderer().dispose();
      g._destructor();
      host.replaceChildren();
      graphRef.current = null;
    };
  }, [reduced]);

  // Dados: reaproveita posições para o layout não "pular" quando o subgrafo muda.
  useEffect(() => {
    const g = graphRef.current;
    if (!g) return;
    const prev = new Map(dataRef.current.nodes.map((n) => [n.id, n]));
    const maxDeg = new Map<string, number>();
    for (const e of edges) {
      maxDeg.set(e.source, (maxDeg.get(e.source) ?? 0) + 1);
      maxDeg.set(e.target, (maxDeg.get(e.target) ?? 0) + 1);
    }
    const hubCut = [...maxDeg.values()].sort((a, b) => b - a)[Math.min(4, maxDeg.size - 1)] ?? 0;
    const ns: N[] = nodes.map((n) => {
      const p = prev.get(n.id);
      return { ...n, x: p?.x, y: p?.y, z: p?.z, hub: (maxDeg.get(n.id) ?? 0) >= hubCut && hubCut > 1 };
    });
    const ls: L[] = edges.map((e) => ({ source: e.source, target: e.target, label: e.label }));
    dataRef.current = { nodes: ns, links: ls };
    g.graphData({ nodes: ns, links: ls });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idKey]);

  // Aparência: esferas + halo + rótulos, arestas e partículas reagem à seleção/hover.
  useEffect(() => {
    const g = graphRef.current;
    const host = hostRef.current;
    if (!g || !host) return;
    const fg = resolveCss(host, "var(--text)").getStyle();
    const bg = resolveCss(host, "var(--bg)").getStyle();
    const edgeBase = resolveCss(host, "var(--border-strong)");
    const edgeHot = resolveCss(host, "var(--accent)");
    const neigh = new Set<string>();
    if (selectedId) {
      neigh.add(selectedId);
      for (const l of dataRef.current.links) {
        const a = idOf(l.source), b = idOf(l.target);
        if (a === selectedId) neigh.add(b);
        if (b === selectedId) neigh.add(a);
      }
    }
    const sphere = new THREE.SphereGeometry(1, 24, 18);
    const halo = haloTexture();
    const showAllLabels = dataRef.current.nodes.length <= 40;

    g.nodeThreeObject((raw: object) => {
      const n = raw as N;
      const sel = n.id === selectedId;
      const dim = selectedId != null && !neigh.has(n.id);
      const col = resolveCss(host, n.color);
      const group = new THREE.Group();
      const mesh = new THREE.Mesh(
        sphere,
        new THREE.MeshLambertMaterial({
          color: col, emissive: col, emissiveIntensity: sel ? 0.7 : 0.3,
          transparent: dim, opacity: dim ? 0.35 : 1,
        }),
      );
      mesh.scale.setScalar(n.r * (sel ? 0.62 : 0.5));
      group.add(mesh);
      const glow = new THREE.Sprite(new THREE.SpriteMaterial({
        map: halo, color: col, transparent: true, depthWrite: false, opacity: dim ? 0.12 : sel ? 0.75 : 0.4,
      }));
      glow.scale.setScalar(n.r * (sel ? 3.6 : 2.6));
      group.add(glow);
      if (sel || n.id === hover || n.hub || showAllLabels) {
        const lab = labelSprite(n.label, fg, bg);
        lab.position.set(0, -(n.r * 0.5 + 5), 0);
        lab.material.opacity = dim ? 0.35 : 1;
        group.add(lab);
      }
      return group;
    });

    const isHot = (l: L) => selectedId != null && (idOf(l.source) === selectedId || idOf(l.target) === selectedId);
    g.linkColor((l: object) => (isHot(l as L) ? `#${edgeHot.getHexString()}` : `#${edgeBase.getHexString()}`))
      .linkWidth((l: object) => (isHot(l as L) ? 1.4 : 0.35))
      .linkDirectionalParticles((l: object) => (reduced ? 0 : isHot(l as L) ? 4 : 1))
      .linkDirectionalParticleWidth((l: object) => (isHot(l as L) ? 2.2 : 1.2))
      .linkDirectionalParticleSpeed(0.006)
      .linkDirectionalParticleColor(() => `#${edgeHot.getHexString()}`);

    return () => { sphere.dispose(); halo.dispose(); };
  }, [selectedId, hover, themeTick, idKey, reduced]);

  // Foco animado: a câmera se aproxima do nó selecionado, mantendo o ângulo atual.
  useEffect(() => {
    const g = graphRef.current;
    if (!g || !selectedId) return;
    const controls = g.controls() as unknown as { autoRotate: boolean };
    controls.autoRotate = false;
    const focus = () => {
      const n = dataRef.current.nodes.find((x) => x.id === selectedId);
      if (!n || n.x == null || n.y == null || n.z == null) return false;
      const dist = 90;
      const len = Math.hypot(n.x, n.y, n.z) || 1;
      const k = 1 + dist / len;
      g.cameraPosition({ x: n.x * k, y: n.y * k, z: n.z * k }, { x: n.x, y: n.y, z: n.z }, reduced ? 0 : 900);
      return true;
    };
    if (focus()) return;
    const timer = window.setTimeout(focus, 700); // layout ainda assentando
    return () => window.clearTimeout(timer);
  }, [selectedId, idKey, reduced]);

  const recenter = () => {
    const g = graphRef.current;
    if (!g) return;
    (g.controls() as unknown as { autoRotate: boolean }).autoRotate = !reduced;
    g.zoomToFit(reduced ? 0 : 700, 40);
  };

  return (
    <div className="gv-canvas gv-canvas3d" role="img" aria-label={t("mind.graph.aria")}>
      <div ref={hostRef} className="gv-3d-host" />
      <div className="gv-zoom">
        <button className="btn btn-ghost compact" onClick={recenter} aria-label="centralizar">◎</button>
      </div>
    </div>
  );
}
