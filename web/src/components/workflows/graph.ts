import type { Graph, RunStatus } from "./api";

const COLORS: Record<string, string> = {
  COMPLETED: "fill:#d8ecd9,stroke:#3d7a41",
  FAILED: "fill:#f5d6d3,stroke:#a8372c",
  RUNNING: "fill:#dde6f5,stroke:#3a63a8",
  PAUSED: "fill:#f7ecc8,stroke:#9a7a14",
  SKIPPED: "fill:#ececec,stroke:#999,stroke-dasharray:4 3",
  ROLLED_BACK: "fill:#f3dfc9,stroke:#a8672c",
};

// Ids de estágio ([a-z0-9_-]) viram ids de nó seguros para o mermaid.
const nid = (id: string) => `n_${id.replace(/[^a-z0-9]/gi, "_")}`;
const label = (s: string) => s.replace(/["\\]/g, "'");

/** Código mermaid do DAG; colore os nós pelo status da execução, se houver. */
export function graphToMermaid(g: Graph, run?: RunStatus | null): string {
  const lines = ["flowchart LR"];
  for (const n of g.nodes) lines.push(`  ${nid(n.id)}["${label(n.id)}<br/><i>${label(n.type)}</i>"]`);
  for (const [a, b] of g.edges) lines.push(`  ${nid(a)} --> ${nid(b)}`);
  if (run) {
    for (const n of g.nodes) {
      const st = run.stages[n.id]?.status;
      if (st && COLORS[st]) lines.push(`  style ${nid(n.id)} ${COLORS[st]}`);
    }
  }
  return lines.join("\n");
}
