import { useEffect, useMemo, useState } from "react";
import { errMsg } from "../mind/http";
import { graphApi, type AgentEdge, type AgentNode } from "./api";
import ForceGraph, { type GEdge, type GNode } from "./ForceGraph";
import { useT } from "../../i18n";

const LOOK: Record<AgentNode["type"], { color: string; r: number; labelKey: "mind.graph.agent" | "mind.graph.skill" | "mind.graph.session" }> = {
  agent: { color: "var(--accent)", r: 14, labelKey: "mind.graph.agent" },
  skill: { color: "var(--warning)", r: 8, labelKey: "mind.graph.skill" },
  session: { color: "var(--text-muted)", r: 6, labelKey: "mind.graph.session" },
};

/** Agente → skills expostas → sessões recentes (e as skills que elas tocaram). */
export default function AgentGraph() {
  const { t } = useT();
  const [data, setData] = useState<{ nodes: AgentNode[]; edges: AgentEdge[] } | null>(null);
  const [error, setError] = useState("");
  const [sel, setSel] = useState<string | null>(null);

  useEffect(() => { graphApi.agents().then(setData).catch((e) => setError(errMsg(e))); }, []);

  const gNodes = useMemo<GNode[]>(() => (data?.nodes ?? []).map((n) => ({ id: n.id, label: n.label, color: LOOK[n.type].color, r: LOOK[n.type].r })), [data]);
  const gEdges = useMemo<GEdge[]>(() => (data?.edges ?? []).map((e) => ({ source: e.source, target: e.target, label: e.label })), [data]);
  const node = data?.nodes.find((n) => n.id === sel);

  if (error) return <p className="banner gv-banner" role="alert">{error}</p>;
  if (!data) return <p className="ax-note ax-loading">{t("mind.loading")}</p>;
  return (
    <div className="gv-layout gv-agents">
      <div className="gv-center">
        <ForceGraph nodes={gNodes} edges={gEdges} selectedId={sel} onSelect={setSel} />
        <div className="gv-stat">
          {Object.entries(LOOK).map(([k, v]) => (<span key={k}><i className="gv-dot" style={{ background: v.color }} />{t(v.labelKey)} </span>))}
        </div>
      </div>
      <aside className="gv-detail">
        {node ? (
          <>
            <h3 className="gv-h">{node.label}</h3>
            <p className="gv-muted">{t(LOOK[node.type].labelKey)}</p>
            <ul className="gv-rels">
              {Object.entries(node.meta).filter(([, v]) => v != null && v !== "").map(([k, v]) => (
                <li key={k}><span className="gv-muted">{k}: </span>{String(v)}</li>
              ))}
            </ul>
          </>
        ) : <p className="gv-muted">{t("mind.graph.clickNode")}</p>}
      </aside>
    </div>
  );
}
