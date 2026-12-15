// Agentes: lista (não grafo) do agente, das skills que ele expõe e das sessões recentes.
// Fonte: GET /graph (build_agent_graph) achatado em linhas.

import { useEffect, useMemo, useState } from "react";
import { errorMessage, useT } from "../../i18n";
import { graphApi, type AgentEdge, type AgentNode } from "../graph/api";
import { EmptyState, Skeleton } from "../ui";

export default function AgentsSection() {
  const { t } = useT();
  const [data, setData] = useState<{ nodes: AgentNode[]; edges: AgentEdge[] } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    graphApi.agents().then(setData).catch((e) => setError(errorMessage(e)));
  }, []);

  const { agents, skills, sessions, usedBy } = useMemo(() => {
    const nodes = data?.nodes ?? [];
    const used = new Map<string, number>();
    for (const e of data?.edges ?? []) if (e.label === "used") used.set(e.target, (used.get(e.target) ?? 0) + 1);
    return {
      agents: nodes.filter((n) => n.type === "agent"),
      skills: nodes.filter((n) => n.type === "skill"),
      sessions: nodes.filter((n) => n.type === "session"),
      usedBy: used,
    };
  }, [data]);

  return (
    <section className="wide">
      <h2>{t("org.agents.title")}</h2>
      {error && <div className="banner">{error}</div>}
      {!data && !error ? (
        <div className="admin-loading"><Skeleton style={{ height: 34 }} /></div>
      ) : data && (
        <>
          <p className="admin-note">{t("org.agents.summary", { agents: agents.length, skills: skills.length, sessions: sessions.length })}</p>

          <h3>{t("org.agents.skills")}</h3>
          {skills.length === 0 ? <EmptyState message={t("org.agents.emptySkills")} /> : (
            <table>
              <thead><tr>
                <th>{t("org.agents.colName")}</th>
                <th>{t("org.agents.colTrust")}</th>
                <th>{t("org.agents.colDescription")}</th>
                <th>{t("org.agents.colUsed")}</th>
              </tr></thead>
              <tbody>
                {skills.map((s) => (
                  <tr key={s.id}>
                    <td>{s.label}</td>
                    <td>{String(s.meta.trust ?? "")}</td>
                    <td>{String(s.meta.description ?? "")}</td>
                    <td className="num">{usedBy.get(s.id) ?? 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h3>{t("org.agents.sessions")}</h3>
          {sessions.length === 0 ? <EmptyState message={t("org.agents.emptySessions")} /> : (
            <table>
              <thead><tr>
                <th>{t("org.agents.colName")}</th>
                <th>{t("org.agents.colMessages")}</th>
                <th>{t("org.agents.colUpdated")}</th>
              </tr></thead>
              <tbody>
                {sessions.map((s) => (
                  <tr key={s.id}>
                    <td>{s.label}</td>
                    <td className="num">{String(s.meta.message_count ?? "")}</td>
                    <td>{s.meta.updated_at ? new Date(String(s.meta.updated_at)).toLocaleString() : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}
