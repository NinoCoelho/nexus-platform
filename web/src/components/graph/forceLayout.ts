/** Simulação de forças mínima (repulsão + molas + gravidade central), sem dependências. */
export interface SimNode { id: string; x: number; y: number; vx: number; vy: number; fixed?: boolean }
export interface SimLink { source: string; target: string }

export interface Sim {
  nodes: SimNode[];
  /** Um passo; devolve true enquanto ainda há energia (alpha) para continuar. */
  step(): boolean;
  /** Reaquece a simulação (ex.: depois de arrastar um nó). */
  reheat(): void;
}

export function createSim(ids: string[], links: SimLink[], seedPos?: Map<string, { x: number; y: number }>): Sim {
  const n = ids.length;
  const nodes: SimNode[] = ids.map((id, i) => {
    const prev = seedPos?.get(id);
    if (prev) return { id, x: prev.x, y: prev.y, vx: 0, vy: 0 };
    const a = (i / Math.max(n, 1)) * Math.PI * 2;
    const r = 40 + Math.sqrt(n) * 14;
    return { id, x: Math.cos(a) * r, y: Math.sin(a) * r, vx: 0, vy: 0 };
  });
  const idx = new Map(nodes.map((nd, i) => [nd.id, i]));
  const edges = links
    .map((l) => [idx.get(l.source), idx.get(l.target)] as const)
    .filter((e): e is readonly [number, number] => e[0] !== undefined && e[1] !== undefined && e[0] !== e[1]);
  let alpha = 1;
  const REST = 70;

  return {
    nodes,
    reheat() { alpha = Math.max(alpha, 0.6); },
    step() {
      if (alpha < 0.012) return false;
      // Repulsão O(n²) — listas já são limitadas pelo endpoint (width/hops).
      for (let i = 0; i < n; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < n; j++) {
          const b = nodes[j];
          let dx = b.x - a.x, dy = b.y - a.y;
          let d2 = dx * dx + dy * dy;
          if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
          if (d2 > 90000) continue;
          const f = (2200 * alpha) / d2;
          const d = Math.sqrt(d2);
          const fx = (dx / d) * f, fy = (dy / d) * f;
          a.vx -= fx; a.vy -= fy; b.vx += fx; b.vy += fy;
        }
      }
      for (const [ai, bi] of edges) {
        const a = nodes[ai], b = nodes[bi];
        const dx = b.x - a.x, dy = b.y - a.y;
        const d = Math.sqrt(dx * dx + dy * dy) || 1;
        const f = ((d - REST) / d) * 0.06 * alpha;
        a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
      }
      for (const nd of nodes) {
        nd.vx -= nd.x * 0.012 * alpha;
        nd.vy -= nd.y * 0.012 * alpha;
        if (nd.fixed) { nd.vx = 0; nd.vy = 0; continue; }
        nd.x += nd.vx; nd.y += nd.vy;
        nd.vx *= 0.6; nd.vy *= 0.6;
      }
      alpha *= 0.985;
      return true;
    },
  };
}
