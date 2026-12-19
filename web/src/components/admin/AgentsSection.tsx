// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Agentes: lista (não grafo) do agente, das skills que ele expõe e das sessões recentes.
// Fonte: GET /graph (build_agent_graph) achatado em linhas.

import { useEffect, useMemo, useState } from "react";
import { errorMessage, useT } from "../../i18n";
import { graphApi, type AgentEdge, type AgentNode } from "../graph/api";
import { EmptyState, Skeleton } from "../ui";
import { useTableView } from "./useTableView";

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

  const meta = (n: AgentNode, k: string) => String(n.meta[k] ?? "");
  const sk = useTableView(skills, (s) => `${s.label} ${meta(s, "trust")} ${meta(s, "description")}`, {
    name: (s) => s.label, trust: (s) => meta(s, "trust"), desc: (s) => meta(s, "description"), used: (s) => usedBy.get(s.id) ?? 0,
  });
  const se = useTableView(sessions, (s) => s.label, {
    name: (s) => s.label, msgs: (s) => Number(s.meta.message_count ?? 0), updated: (s) => String(s.meta.updated_at ?? ""),
  });
  // A mesma caixa de busca filtra skills e sessões.
  const q = sk.q;
  if (se.q !== q) se.setQ(q);

  return (
    <section className="wide">
      <h2>{t("org.agents.title")}</h2>
      {error && <div className="banner">{error}</div>}
      {!data && !error ? (
        <div className="admin-loading"><Skeleton style={{ height: 34 }} /></div>
      ) : data && (
        <>
          <p className="admin-note">{t("org.agents.summary", { agents: agents.length, skills: skills.length, sessions: sessions.length })}</p>

          <div className="admin-table-search">
            <input type="search" value={q} placeholder={t("org.agents.search")} aria-label={t("org.agents.search")} onChange={(e) => sk.setQ(e.target.value)} />
            {q.trim() !== "" && (
              <span className="t-caption">
                {t("org.agents.filtered", { shown: sk.view.length + se.view.length, total: skills.length + sessions.length })}
              </span>
            )}
          </div>

          <h3>{t("org.agents.skills")}</h3>
          {skills.length === 0 ? <EmptyState message={t("org.agents.emptySkills")} /> : sk.view.length === 0 ? <EmptyState message={t("org.search.empty")} /> : (
            <table>
              <thead><tr>
                <sk.Th k="name">{t("org.agents.colName")}</sk.Th>
                <sk.Th k="trust">{t("org.agents.colTrust")}</sk.Th>
                <sk.Th k="desc">{t("org.agents.colDescription")}</sk.Th>
                <sk.Th k="used">{t("org.agents.colUsed")}</sk.Th>
              </tr></thead>
              <tbody>
                {sk.view.map((s) => (
                  <tr key={s.id}>
                    <td>{s.label}</td>
                    <td><span className={`admin-trust ${meta(s, "trust")}`}>{meta(s, "trust")}</span></td>
                    <td>{String(s.meta.description ?? "")}</td>
                    <td className="num">{usedBy.get(s.id) ?? 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h3>{t("org.agents.sessions")}</h3>
          {sessions.length === 0 ? <EmptyState message={t("org.agents.emptySessions")} /> : se.view.length === 0 ? <EmptyState message={t("org.search.empty")} /> : (
            <table>
              <thead><tr>
                <se.Th k="name">{t("org.agents.colName")}</se.Th>
                <se.Th k="msgs">{t("org.agents.colMessages")}</se.Th>
                <se.Th k="updated">{t("org.agents.colUpdated")}</se.Th>
              </tr></thead>
              <tbody>
                {se.view.map((s) => (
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
