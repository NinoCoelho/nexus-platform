// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { errMsg } from "../mind/http";
import { graphApi, type KDetail, type KEntity, type KHealth, type KHit, type KStats, type KSubgraph } from "./api";
import { rootMap, typeColor } from "./colors";
import TaxonomyPanel from "./TaxonomyPanel";
import ForceGraph, { type GEdge, type GNode } from "./OrganicGraph";
import { useT } from "../../i18n";

const nodeR = (degree: number) => 5 + Math.min(10, Math.sqrt(degree) * 2.2);

export default function KnowledgeGraph({ onOpenInVault }: { onOpenInVault?: (path: string) => void }) {
  const { t } = useT();
  const [stats, setStats] = useState<KStats | null>(null);
  const [health, setHealth] = useState<KHealth | null>(null);
  const [list, setList] = useState<KEntity[]>([]);
  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<KDetail | null>(null);
  const [sub, setSub] = useState<KSubgraph>({ nodes: [], edges: [] });
  const [ask, setAsk] = useState("");
  const [hits, setHits] = useState<KHit[] | null>(null);
  const [error, setError] = useState("");
  const [roots, setRoots] = useState<Map<string, string>>(new Map());
  const [taxRev, setTaxRev] = useState(0);
  const colorOf = useCallback((ty: string) => typeColor(roots.get(ty) ?? ty), [roots]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    void (async () => {
      try {
        const [s, h] = await Promise.all([graphApi.stats(), graphApi.health().catch(() => null)]);
        setStats(s);
        setHealth(h);
      } catch (e) { setError(errMsg(e)); }
      finally { setLoading(false); }
    })();
  }, []);

  useEffect(() => {
    graphApi.taxonomy().then((r) => setRoots(rootMap(r.tree))).catch(() => undefined);
  }, [taxRev]);

  useEffect(() => {
    if (stats && !stats.enabled) return;
    const timer = setTimeout(() => {
      graphApi.entities(search.trim(), typeFilter)
        .then((r) => {
          const sorted = [...r.entities].sort((a, b) => b.degree - a.degree);
          setList(sorted);
          // Primeira carga: abre a entidade mais conectada para o grafo nascer preenchido.
          setSelected((cur) => cur ?? sorted[0]?.id ?? null);
        })
        .catch((e) => setError(errMsg(e)));
    }, 200);
    return () => clearTimeout(timer);
  }, [search, typeFilter, stats]);

  useEffect(() => {
    if (selected == null) return;
    let alive = true;
    setDetail(null);
    void Promise.all([graphApi.detail(selected), graphApi.subgraph(selected)])
      .then(([d, g]) => { if (alive) { setDetail(d); setSub(g); } })
      .catch((e) => alive && setError(errMsg(e)));
    return () => { alive = false; };
  }, [selected]);

  const runAsk = useCallback(async () => {
    const text = ask.trim();
    if (!text) { setHits(null); return; }
    setError("");
    try {
      const r = await graphApi.query(text);
      setHits(r.results);
      if (r.subgraph.nodes.length) { setSub({ nodes: r.subgraph.nodes, edges: r.subgraph.edges }); setSelected(null); setDetail(null); }
    } catch (e) { setError(errMsg(e)); }
  }, [ask]);

  const gNodes = useMemo<GNode[]>(
    () => sub.nodes.map((n) => ({ id: String(n.id), label: n.name, color: colorOf(n.type), r: nodeR(n.degree) })),
    [sub.nodes, colorOf],
  );
  const gEdges = useMemo<GEdge[]>(
    () => sub.edges.map((e) => ({ source: String(e.source), target: String(e.target), label: e.relation })),
    [sub.edges],
  );
  const types = useMemo(() => Object.entries(stats?.types ?? {}).sort((a, b) => b[1] - a[1]), [stats]);

  if (loading) return <p className="ax-note ax-loading">{t("mind.loading")}</p>;
  if (stats && !stats.enabled) {
    return (
      <div className="gv-empty">
        <p>{t("mind.kg.disabled")}</p>
        {health?.error && <p className="gv-muted">{String(health.error)}</p>}
      </div>
    );
  }

  return (
    <div className="gv-layout">
      <aside className="gv-side">
        <form className="gv-ask" onSubmit={(e) => { e.preventDefault(); void runAsk(); }}>
          <Input aria-label={t("mind.kg.ask.aria")} placeholder={t("mind.kg.ask.placeholder")} value={ask} onChange={(e) => setAsk(e.target.value)} />
          <Button type="submit" variant="primary" size="compact" disabled={!ask.trim()}>{t("mind.kg.search")}</Button>
        </form>
        <Input aria-label={t("mind.kg.filter.aria")} placeholder={t("mind.kg.filter.placeholder")} value={search} onChange={(e) => setSearch(e.target.value)} />
        <div className="gv-chips">
          <button className={`gv-chip ${typeFilter === null ? "on" : ""}`} onClick={() => setTypeFilter(null)}>{t("mind.kg.chipAll", { n: stats?.entities ?? 0 })}</button>
          {types.map(([ty, n]) => (
            <button key={ty} className={`gv-chip ${typeFilter === ty ? "on" : ""}`} onClick={() => setTypeFilter(typeFilter === ty ? null : ty)}>
              <i className="gv-dot" style={{ background: colorOf(ty) }} />{ty} {n}
            </button>
          ))}
        </div>
        <TaxonomyPanel activeType={typeFilter} onPickType={setTypeFilter} onChanged={() => { setTaxRev((x) => x + 1); graphApi.stats().then(setStats).catch(() => undefined); }} />
        <div className="gv-list">
          {list.map((e) => (
            <button key={e.id} className={`gv-row ${selected === e.id ? "active" : ""}`} onClick={() => { setSelected(e.id); setHits(null); }}>
              <i className="gv-dot" style={{ background: colorOf(e.type) }} />
              <span className="gv-row-name">{e.name}</span>
              <span className="gv-row-n">{e.degree}</span>
            </button>
          ))}
          {list.length === 0 && <p className="gv-muted">{t("mind.kg.noEntities")}</p>}
        </div>
      </aside>

      <div className="gv-center">
        {error && <p className="banner gv-banner" role="alert">{error}</p>}
        {gNodes.length > 0
          ? <ForceGraph nodes={gNodes} edges={gEdges} selectedId={selected == null ? null : String(selected)} onSelect={(id) => { setSelected(Number(id)); setHits(null); }} />
          : <div className="gv-empty"><p>{t("mind.kg.emptyGraph")}</p></div>}
        {stats && <div className="gv-stat">{t("mind.kg.stat", { entities: stats.entities, triples: stats.triples })}</div>}
      </div>

      <aside className="gv-detail">
        {hits ? (
          <>
            <h3 className="gv-h">{t("mind.kg.results")}</h3>
            {hits.length === 0 && <p className="gv-muted">{t("mind.kg.noResults")}</p>}
            {hits.map((h) => (
              <div key={h.chunk_id} className="gv-hit">
                <button className="link" onClick={() => onOpenInVault?.(h.source_path)}>{h.source_path}</button>
                {h.heading && <span className="gv-muted"> · {h.heading}</span>}
                <p>{h.content.slice(0, 260)}</p>
              </div>
            ))}
          </>
        ) : detail?.entity ? (
          <>
            {detail.type_path && detail.type_path.length > 1 && <div className="gv-crumb">{detail.type_path.join(" › ")}</div>}
            <h3 className="gv-h">{detail.entity.name}</h3>
            <p className="gv-muted"><i className="gv-dot" style={{ background: colorOf(detail.entity.type) }} />{detail.entity.type} · {t("mind.kg.connections", { n: detail.degree })}</p>
            {detail.entity.description && <p className="gv-desc">{detail.entity.description}</p>}
            <h4 className="gv-sub">{t("mind.kg.relations")}</h4>
            {detail.relations.length === 0 && <p className="gv-muted">{t("mind.kg.none")}</p>}
            <ul className="gv-rels">
              {detail.relations.map((r, i) => (
                <li key={i}>
                  <span className="gv-muted">{r.direction === "outgoing" ? "→" : "←"} {r.relation}</span>{" "}
                  <button className="link" onClick={() => setSelected(r.entity_id)}>{r.entity_name}</button>
                </li>
              ))}
            </ul>
            {detail.chunks.length > 0 && <h4 className="gv-sub">{t("mind.kg.mentions")}</h4>}
            <ul className="gv-rels">
              {detail.chunks.map((c) => (
                <li key={c.chunk_id}>
                  <button className="link" onClick={() => onOpenInVault?.(c.source_path)}>{c.source_path}</button>
                  {c.heading && <span className="gv-muted"> · {c.heading}</span>}
                </li>
              ))}
            </ul>
          </>
        ) : <p className="gv-muted">{t("mind.kg.select")}</p>}
      </aside>
    </div>
  );
}
