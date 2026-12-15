// Roteamento (NAIE fase 4): status, resumo dos últimos dias, quebras por
// modelo/origem/política, comparação do modo sombra e trilha de decisões
// (filtros + "carregar mais"; a linha expande os candidatos). Leitura pura;
// rota ausente (gateway velho) vira aviso — nunca quebra o resto do Admin.

import { Fragment, useCallback, useEffect, useState } from "react";
import { ApiError } from "../../api";
import { strategyLabel } from "../../apiModels";
import {
  formatUsd, getRoutingStatus, getRoutingSummary, listRoutingDecisions, reasoningWord, sourceLabel,
  type RoutingDecision, type RoutingStatus, type RoutingSummary,
} from "../../apiRouting";
import { EmptyState, Skeleton } from "../ui";
import "../../styles/models.css";

const SOURCES = ["affinity", "classified", "pinned", "explicit"];
const STATUSES = [
  { id: "ok", label: "ok" },
  { id: "error", label: "erro" },
  { id: "client_abort", label: "cancelada" },
];

const pct = (v: number | null) => (v == null ? "—" : `${(v * 100).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`);
const unavailable = (e: unknown) =>
  e instanceof ApiError && (e.status === 404 || e.status === 405)
    ? "Observabilidade de roteamento ainda não disponível neste gateway."
    : String(e);

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="admin-stat" title={hint}>
      <span className="muted">{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function Breakdown({ title, data, label }: { title: string; data: Record<string, number>; label: (k: string) => string }) {
  const rows = Object.entries(data).sort((a, b) => b[1] - a[1]);
  return (
    <div>
      <h4>{title}</h4>
      {rows.length === 0 ? (
        <p className="muted">sem dados</p>
      ) : (
        <table>
          <tbody>
            {rows.map(([k, n]) => (
              <tr key={k}>
                <td>{label(k) || "—"}</td>
                <td className="num">{n}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export default function RoutingSection() {
  const [status, setStatus] = useState<RoutingStatus | null>(null);
  const [summary, setSummary] = useState<RoutingSummary | null>(null);
  const [days, setDays] = useState(7);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError("");
    Promise.allSettled([getRoutingStatus(), getRoutingSummary(days)]).then(([st, su]) => {
      if (!alive) return;
      if (st.status === "fulfilled") setStatus(st.value);
      if (su.status === "fulfilled") setSummary(su.value);
      else setError(unavailable(su.reason));
      setLoading(false);
    });
    return () => { alive = false; };
  }, [days]);

  return (
    <section className="wide">
      <h2>Roteamento</h2>

      <div className="admin-toolbar">
        <select value={days} aria-label="Período do resumo" onChange={(e) => setDays(Number(e.target.value))}>
          {[1, 7, 30].map((d) => (
            <option key={d} value={d}>{d === 1 ? "últimas 24 h" : `últimos ${d} dias`}</option>
          ))}
        </select>
      </div>

      {status && (
        <p className="routing-status">
          Modo sombra: <strong>{status.shadow ? "ligado" : "desligado"}</strong>
          {status.max_total_attempts != null && <> · máx. {status.max_total_attempts} tentativas por turno</>}
          {status.retention_days != null && <> · decisões guardadas por {status.retention_days} dias</>}
          {status.classifier_download && (
            <>
              {" "}· classificador {status.classifier_impl}: modelo{" "}
              <strong>
                {{ idle: "aguardando", downloading: "baixando", ready: "pronto", error: "com erro" }[
                  status.classifier_download.state
                ] ?? status.classifier_download.state}
              </strong>
              {status.classifier_download.reason && <> ({status.classifier_download.reason})</>}
            </>
          )}
        </p>
      )}

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading"><Skeleton style={{ height: 34 }} /><Skeleton style={{ height: 34 }} /></div>
      ) : summary ? (
        <>
          <div className="admin-stats-row">
            <Stat label="Decisões" value={summary.total.toLocaleString("pt-BR")} />
            <Stat label="Fallback" value={pct(summary.fallback_rate)} hint="Turnos que precisaram de outro modelo" />
            <Stat
              label="Tentativas (média)"
              value={summary.avg_attempts == null ? "—" : summary.avg_attempts.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}
            />
            <Stat label="Erros" value={pct(summary.error_rate)} />
            <Stat
              label="Custo estimado"
              value={formatUsd(summary.by_model.reduce((a, m) => a + (m.est_usd ?? 0), 0))}
            />
            <Stat
              label="Custo real"
              value={formatUsd(summary.by_model.reduce((a, m) => a + (m.actual_usd ?? 0), 0))}
            />
          </div>

          <div className="routing-block">
            <h3>Por modelo</h3>
            {summary.by_model.length === 0 ? (
              <EmptyState message="nenhuma decisão no período" />
            ) : (
              <table>
                <thead>
                  <tr><th>Modelo</th><th>Decisões</th><th>Estimado</th><th>Real</th></tr>
                </thead>
                <tbody>
                  {summary.by_model.map((m) => (
                    <tr key={m.model}>
                      <td><strong>{m.model}</strong></td>
                      <td className="num">{m.count}</td>
                      <td className="num">{formatUsd(m.est_usd)}</td>
                      <td className="num">{formatUsd(m.actual_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <div className="routing-block routing-split">
            <Breakdown title="Por origem" data={summary.by_source} label={sourceLabel} />
            <Breakdown title="Por política" data={summary.by_policy} label={(k) => (k === "none" || k === "" ? "sem política (modelo explícito)" : strategyLabel(k))} />
          </div>

          {status?.shadow && summary.shadow && (
            <div className="routing-block">
              <h3>Modo sombra</h3>
              <div className="admin-stats-row">
                <Stat label="Comparadas" value={summary.shadow.compared.toLocaleString("pt-BR")} />
                <Stat label="Concordam" value={summary.shadow.agree.toLocaleString("pt-BR")} />
                <Stat label="Divergem" value={summary.shadow.disagree.toLocaleString("pt-BR")} />
                <Stat
                  label="Concordância"
                  value={summary.shadow.compared ? pct(summary.shadow.agree / summary.shadow.compared) : "—"}
                />
              </div>
            </div>
          )}
          {summary.classifier_shadow && summary.classifier_shadow.compared > 0 && (
            <div className="routing-block">
              <h3>Classificador × heurística</h3>
              <p className="muted">
                Em cada turno, o nível de dificuldade que o classificador em uso decidiu
                comparado ao que a heurística decidiria. Divergências aparecem no detalhe
                de cada decisão.
              </p>
              <div className="admin-stats-row">
                <Stat label="Comparadas" value={summary.classifier_shadow.compared.toLocaleString("pt-BR")} />
                <Stat label="Concordam" value={summary.classifier_shadow.agree.toLocaleString("pt-BR")} />
                <Stat label="Divergem" value={summary.classifier_shadow.disagree.toLocaleString("pt-BR")} />
                <Stat
                  label="Concordância"
                  value={pct(summary.classifier_shadow.agree / summary.classifier_shadow.compared)}
                />
              </div>
            </div>
          )}
        </>
      ) : null}

      {!error && <Decisions models={summary?.by_model.map((m) => m.model) ?? []} />}
    </section>
  );
}

/* ---- trilha de decisões ----------------------------------------------------- */

function Decisions({ models }: { models: string[] }) {
  const [items, setItems] = useState<RoutingDecision[]>([]);
  const [next, setNext] = useState<number | string | null>(null);
  const [model, setModel] = useState("");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<number | string | null>(null);

  const load = useCallback(async (before: number | string | null) => {
    setLoading(true);
    setError("");
    try {
      const r = await listRoutingDecisions({ model, source, status, before_id: before });
      setItems((cur) => (before == null ? r.items : [...cur, ...r.items]));
      setNext(r.next_before_id);
    } catch (e) {
      setError(unavailable(e));
    } finally {
      setLoading(false);
    }
  }, [model, source, status]);

  useEffect(() => { void load(null); }, [load]);

  return (
    <div className="routing-block">
      <h3>Decisões</h3>
      <div className="admin-toolbar models-toolbar">
        <select value={model} aria-label="Filtrar por modelo" onChange={(e) => setModel(e.target.value)}>
          <option value="">todos os modelos</option>
          {models.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
        <select value={source} aria-label="Filtrar por origem" onChange={(e) => setSource(e.target.value)}>
          <option value="">todas as origens</option>
          {SOURCES.map((s) => <option key={s} value={s}>{sourceLabel(s)}</option>)}
        </select>
        <select value={status} aria-label="Filtrar por status" onChange={(e) => setStatus(e.target.value)}>
          <option value="">qualquer status</option>
          {STATUSES.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
        </select>
      </div>

      {error && <div className="banner">{error}</div>}

      {items.length === 0 ? (
        loading ? <Skeleton style={{ height: 34 }} /> : !error && <EmptyState message="nenhuma decisão registrada" />
      ) : (
        <table>
          <thead>
            <tr><th>Quando</th><th>Usuário</th><th>Modelo</th><th>Origem</th><th>Tent.</th><th>Estim.</th><th>Real</th><th>Status</th></tr>
          </thead>
          <tbody>
            {items.map((d) => {
              const isOpen = open === d.id;
              return (
                <Fragment key={d.id}>
                  <tr
                    className="admin-row"
                    tabIndex={0}
                    aria-expanded={isOpen}
                    onClick={() => setOpen(isOpen ? null : d.id)}
                    onKeyDown={(e) => e.key === "Enter" && setOpen(isOpen ? null : d.id)}
                  >
                    <td className="muted">{d.ts ? new Date(d.ts).toLocaleString("pt-BR") : "—"}</td>
                    <td>{d.user || "—"}</td>
                    <td><strong>{d.model || "—"}</strong></td>
                    <td className="muted">{sourceLabel(d.route_source) || "—"}</td>
                    <td className="num">{d.attempts ?? "—"}</td>
                    <td className="num">{formatUsd(d.cost_estimate_usd)}</td>
                    <td className="num">{formatUsd(d.cost_actual_usd)}</td>
                    <td>{d.status || "—"}</td>
                  </tr>
                  {isOpen && (
                    <tr className="routing-detail">
                      <td colSpan={8}>
                        <DecisionDetail d={d} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}

      {next != null && (
        <button type="button" className="routing-more" disabled={loading} onClick={() => void load(next)}>
          {loading ? "carregando…" : "carregar mais"}
        </button>
      )}
    </div>
  );
}

function DecisionDetail({ d }: { d: RoutingDecision }) {
  const req = reasoningWord(d.reasoning_requested) || d.reasoning_requested || "—";
  const eff = reasoningWord(d.reasoning_effective) || d.reasoning_effective || "—";
  const rows: [string, string][] = [
    ["Pedido", d.requested || "—"],
    ["Política", [d.policy && strategyLabel(d.policy), d.tier, d.domain].filter(Boolean).join(" · ") || "—"],
    ["Raciocínio", `pedido: ${req} · efetivo: ${eff}`],
    ["Upstream", [d.upstream_model, d.provider_id].filter(Boolean).join(" @ ") || "—"],
    ["Fallback", d.fallback_model || "—"],
    ["Latência", d.latency_ms == null ? "—" : `${d.latency_ms.toLocaleString("pt-BR")} ms`],
  ];
  if (d.http_status != null && d.http_status >= 400) rows.push(["HTTP", String(d.http_status)]);
  if (d.classifier) {
    const other = d.classifier_shadow_tier;
    rows.push([
      "Classificador",
      `${d.classifier} · ${d.classifier_tier || d.tier || "—"}${
        other ? ` · heurística: ${other}${other === (d.classifier_tier || d.tier) ? "" : " (diverge)"}` : ""
      }`,
    ]);
  }
  if (d.shadow_model) rows.push(["Sombra", `${d.shadow_model}${d.shadow_policy ? ` (${strategyLabel(d.shadow_policy)})` : ""}`]);
  const ranked = [...d.candidates].sort((a, b) => Number(!!a.discarded) - Number(!!b.discarded) || (b.score ?? 0) - (a.score ?? 0));
  return (
    <>
      <dl>
        {rows.map(([k, v]) => (<Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>))}
      </dl>
      <strong>Candidatos</strong>
      {ranked.length === 0 ? (
        <p className="muted">sem candidatos registrados</p>
      ) : (
        <ol>
          {ranked.map((c, i) => (
            <li key={`${c.model}-${i}`} className={c.discarded ? "discarded" : undefined}>
              {c.model}
              {c.score != null && <> · {c.score.toLocaleString("pt-BR", { maximumFractionDigits: 3 })}</>}
              {c.discarded ? <> · descartado{typeof c.discarded === "string" ? `: ${c.discarded}` : c.reason ? `: ${c.reason}` : ""}</> : null}
            </li>
          ))}
        </ol>
      )}
    </>
  );
}
