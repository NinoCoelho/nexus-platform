// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Routing (NAIE phase 4): status, summary of the last days, breakdowns by
// model/origin/policy, shadow-mode comparison and decision trail
// (filters + "load more"; the row expands the candidates). Read-only;
// missing route (old gateway) becomes a notice — never breaks the rest of Admin.

import { Fragment, useCallback, useEffect, useState } from "react";
import { ApiError } from "../../api";
import { strategyLabel } from "../../apiModels";
import { errorMessage, fmtDateTime, fmtNumber, t, useT, type I18nKey } from "../../i18n";
import {
  formatUsd, getRoutingStatus, getRoutingSummary, listRoutingDecisions, reasoningWord, resetRoutingClassifier,
  setRoutingClassifier, sourceLabel,
  type ClassifierOverride, type RoutingDecision, type RoutingStatus, type RoutingSummary,
} from "../../apiRouting";
import { EmptyState, Skeleton } from "../ui";
import "../../styles/models.css";
import { useConfirm } from "../../hooks/useConfirm";

const SOURCES = ["affinity", "classified", "pinned", "explicit"];
// Translated text with a part in <strong>: the key carries the marker in place of that part.
const SPLIT = "\u0001";
function withStrong(text: string, strong: string) {
  const [a, b] = text.split(SPLIT);
  return (
    <>
      {a}
      <strong>{strong}</strong>
      {b}
    </>
  );
}

const DL_STATES = ["idle", "downloading", "ready", "error"];
const STATUS_IDS = ["ok", "error", "client_abort"];

const pct = (v: number | null) => (v == null ? "—" : `${fmtNumber(v * 100, { maximumFractionDigits: 1 })}%`);
const unavailable = (e: unknown) =>
  e instanceof ApiError && (e.status === 404 || e.status === 405)
    ? t("admin.routing.unavailable")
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
  const { t } = useT();
  const rows = Object.entries(data).sort((a, b) => b[1] - a[1]);
  return (
    <div>
      <h4>{title}</h4>
      {rows.length === 0 ? (
        <p className="muted">{t("admin.routing.noData")}</p>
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

const IMPLS: ClassifierOverride["implementation"][] = ["heuristic", "spawn_router", "onnx"];

// Seletor do classificador de complexidade (PUT/DELETE /admin/routing/classifier).
// The heuristic is always the deterministic fallback; the server validates and rejects
// unusable config (422) — its detail shows up here.
function ClassifierPicker({ status, onChanged }: { status: RoutingStatus; onChanged: (notice: string) => void }) {
  const { t } = useT();
  const ov = status.classifier_override;
  const [impl, setImpl] = useState<ClassifierOverride["implementation"]>(
    IMPLS.find((i) => i === (ov?.implementation ?? status.classifier_impl)) ?? "heuristic",
  );
  const [autoDownload, setAutoDownload] = useState(ov?.auto_download ?? true);
  const [modelPath, setModelPath] = useState(ov?.model_path ?? "");
  const [tokenizerPath, setTokenizerPath] = useState(ov?.tokenizer_path ?? "");
  const [inputNames, setInputNames] = useState((ov?.input_names ?? ["input_ids", "attention_mask"]).join(", "));
  const [timeoutMs, setTimeoutMs] = useState(String(ov?.timeout_ms ?? 500));
  const [busy, setBusy] = useState(false);
  const [errorText, setErrorText] = useState("");

  const run = async (fn: () => Promise<void>, okText: string) => {
    setBusy(true);
    setErrorText("");
    try {
      await fn();
      onChanged(okText); // the parent keeps the notice: this form remounts with the new state
    } catch (e) {
      setErrorText(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const [confirm, confirmEl] = useConfirm();
  const reset = async () => {
    if (!(await confirm({ title: t("admin.routing.classifier.reset"), message: t("admin.routing.classifier.resetConfirm"), confirmLabel: t("admin.routing.classifier.reset") }))) return;
    await run(resetRoutingClassifier, t("admin.routing.classifier.saved"));
  };

  const save = () => {
    const body: ClassifierOverride = { implementation: impl };
    if (impl === "spawn_router") body.auto_download = autoDownload;
    if (impl === "onnx") {
      body.model_path = modelPath.trim();
      if (tokenizerPath.trim()) body.tokenizer_path = tokenizerPath.trim();
      body.input_names = inputNames.split(",").map((v) => v.trim()).filter(Boolean);
      body.timeout_ms = Number(timeoutMs);
    }
    void run(() => setRoutingClassifier(body), t("admin.routing.classifier.saved"));
  };

  return (
    <div className="routing-classifier">
      {confirmEl}
      <h3>{t("admin.routing.classifier.title")}</h3>
      <p className="muted">{t("admin.routing.classifier.hint")}</p>
      <div className="admin-toolbar">
        <label>
          {t("admin.routing.classifier.impl")}{" "}
          <select value={impl} disabled={busy} onChange={(e) => setImpl(e.target.value as ClassifierOverride["implementation"])}>
            {IMPLS.map((i) => (
              <option key={i} value={i}>{t(`admin.routing.classifier.impl.${i}` as I18nKey)}</option>
            ))}
          </select>
        </label>
        <span className="muted">
          {status.classifier_source === "panel"
            ? t("admin.routing.classifier.sourcePanel")
            : t("admin.routing.classifier.sourceToml")}
        </span>
      </div>
      {impl === "spawn_router" && (
        <label>
          <input type="checkbox" checked={autoDownload} disabled={busy} onChange={(e) => setAutoDownload(e.target.checked)} />{" "}
          {t("admin.routing.classifier.autoDownload")}
        </label>
      )}
      {impl === "onnx" && (
        <div className="routing-classifier-fields">
          <label>
            {t("admin.routing.classifier.modelPath")}
            <input value={modelPath} disabled={busy} onChange={(e) => setModelPath(e.target.value)} placeholder="/…/model.onnx" />
          </label>
          <label>
            {t("admin.routing.classifier.tokenizerPath")}
            <input value={tokenizerPath} disabled={busy} onChange={(e) => setTokenizerPath(e.target.value)} />
          </label>
          <label>
            {t("admin.routing.classifier.inputNames")}
            <input value={inputNames} disabled={busy} onChange={(e) => setInputNames(e.target.value)} />
          </label>
          <label>
            {t("admin.routing.classifier.timeout")}
            <input type="number" min={50} max={30000} value={timeoutMs} disabled={busy} onChange={(e) => setTimeoutMs(e.target.value)} />
          </label>
        </div>
      )}
      <div className="admin-toolbar">
        <button type="button" disabled={busy || (impl === "onnx" && !modelPath.trim())} onClick={save}>
          {t("admin.routing.classifier.save")}
        </button>
        {status.classifier_source === "panel" && (
          <button
            type="button"
            className="ghost"
            disabled={busy}
            onClick={() => void reset()}
          >
            {t("admin.routing.classifier.reset")}
          </button>
        )}
      </div>
      {status.classifier_fallback.active && (
        <div className="banner">
          {t("admin.routing.classifier.fallbackActive")}
          {status.classifier_fallback.reason && <> ({status.classifier_fallback.reason})</>}
        </div>
      )}
      {errorText && <div className="banner" role="alert">{errorText}</div>}
    </div>
  );
}

export default function RoutingSection() {
  const { t } = useT();
  const [status, setStatus] = useState<RoutingStatus | null>(null);
  const [summary, setSummary] = useState<RoutingSummary | null>(null);
  const [days, setDays] = useState(7);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [notice, setNotice] = useState("");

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
  }, [days, reload]);

  return (
    <section className="wide">
      <h2>{t("admin.routing.title")}</h2>

      <div className="admin-toolbar">
        <select value={days} aria-label={t("admin.routing.periodAria")} onChange={(e) => setDays(Number(e.target.value))}>
          {[1, 7, 30].map((d) => (
            <option key={d} value={d}>{d === 1 ? t("admin.routing.last24h") : t("admin.routing.lastDays", { d })}</option>
          ))}
        </select>
      </div>

      {status && (
        <p className="routing-status">
          {withStrong(t("admin.routing.shadowMode", { state: SPLIT }), status.shadow ? t("admin.routing.on") : t("admin.routing.off"))}
          {status.max_total_attempts != null && <> · {t("admin.routing.maxAttempts", { n: status.max_total_attempts })}</>}
          {status.retention_days != null && <> · {t("admin.routing.retention", { n: status.retention_days })}</>}
          {status.classifier_download && (
            <>
              {" "}· {withStrong(
                t("admin.routing.classifierStatus", { impl: status.classifier_impl ?? "", state: SPLIT }),
                DL_STATES.includes(status.classifier_download.state)
                  ? t(`admin.routing.dl.${status.classifier_download.state}` as I18nKey)
                  : status.classifier_download.state,
              )}
              {status.classifier_download.reason && <> ({status.classifier_download.reason})</>}
            </>
          )}
        </p>
      )}

      {status && (
        // key: the form restarts with what the server returned after save/reset
        <ClassifierPicker
          key={`${status.classifier_source}:${JSON.stringify(status.classifier_override)}`}
          status={status}
          onChanged={(text) => { setNotice(text); setReload((n) => n + 1); }}
        />
      )}
      {notice && <p className="muted" role="status">{notice}</p>}

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading"><Skeleton style={{ height: 34 }} /><Skeleton style={{ height: 34 }} /></div>
      ) : summary ? (
        <>
          <div className="admin-stats-row">
            <Stat label={t("admin.routing.stat.decisions")} value={fmtNumber(summary.total)} />
            <Stat label={t("admin.routing.stat.fallback")} value={pct(summary.fallback_rate)} hint={t("admin.routing.stat.fallbackHint")} />
            <Stat
              label={t("admin.routing.stat.attempts")}
              value={summary.avg_attempts == null ? "—" : fmtNumber(summary.avg_attempts, { maximumFractionDigits: 2 })}
            />
            <Stat label={t("admin.routing.stat.errors")} value={pct(summary.error_rate)} />
            <Stat
              label={t("admin.routing.stat.costEst")}
              value={formatUsd(summary.by_model.reduce((a, m) => a + (m.est_usd ?? 0), 0))}
            />
            <Stat
              label={t("admin.routing.stat.costActual")}
              value={formatUsd(summary.by_model.reduce((a, m) => a + (m.actual_usd ?? 0), 0))}
            />
          </div>

          <div className="routing-block">
            <h3>{t("admin.routing.byModel")}</h3>
            {summary.by_model.length === 0 ? (
              <EmptyState message={t("admin.routing.noneInPeriod")} />
            ) : (
              <table>
                <thead>
                  <tr><th>{t("admin.routing.col.model")}</th><th>{t("admin.routing.stat.decisions")}</th><th>{t("admin.routing.col.estimated")}</th><th>{t("admin.routing.col.actual")}</th></tr>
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
            <Breakdown title={t("admin.routing.bySource")} data={summary.by_source} label={sourceLabel} />
            {Object.keys(summary.by_affinity_reason).length > 0 && (
              <Breakdown
                title={t("admin.routing.byAffinityReason")}
                data={summary.by_affinity_reason}
                label={(k) => t(`admin.routing.affinity.${k}` as I18nKey)}
              />
            )}
            <Breakdown title={t("admin.routing.byPolicy")} data={summary.by_policy} label={(k) => (k === "none" || k === "" ? t("admin.routing.noPolicy") : strategyLabel(k))} />
          </div>

          {status?.shadow && summary.shadow && (
            <div className="routing-block">
              <h3>{t("admin.routing.shadowTitle")}</h3>
              <div className="admin-stats-row">
                <Stat label={t("admin.routing.shadow.compared")} value={fmtNumber(summary.shadow.compared)} />
                <Stat label={t("admin.routing.shadow.agree")} value={fmtNumber(summary.shadow.agree)} />
                <Stat label={t("admin.routing.shadow.disagree")} value={fmtNumber(summary.shadow.disagree)} />
                <Stat
                  label={t("admin.routing.shadow.agreement")}
                  value={summary.shadow.compared ? pct(summary.shadow.agree / summary.shadow.compared) : "—"}
                />
              </div>
            </div>
          )}
          {summary.classifier_shadow && summary.classifier_shadow.compared > 0 && (
            <div className="routing-block">
              <h3>{t("admin.routing.classifierVsHeuristic")}</h3>
              <p className="muted">
                {t("admin.routing.classifierNote")}
              </p>
              <div className="admin-stats-row">
                <Stat label={t("admin.routing.shadow.compared")} value={fmtNumber(summary.classifier_shadow.compared)} />
                <Stat label={t("admin.routing.shadow.agree")} value={fmtNumber(summary.classifier_shadow.agree)} />
                <Stat label={t("admin.routing.shadow.disagree")} value={fmtNumber(summary.classifier_shadow.disagree)} />
                <Stat
                  label={t("admin.routing.shadow.agreement")}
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

/* ---- decision trail ----------------------------------------------------- */

function Decisions({ models }: { models: string[] }) {
  const { t } = useT();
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
      <h3>{t("admin.routing.stat.decisions")}</h3>
      <div className="admin-toolbar models-toolbar">
        <select value={model} aria-label={t("admin.routing.filter.modelAria")} onChange={(e) => setModel(e.target.value)}>
          <option value="">{t("admin.routing.filter.allModels")}</option>
          {models.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
        <select value={source} aria-label={t("admin.routing.filter.sourceAria")} onChange={(e) => setSource(e.target.value)}>
          <option value="">{t("admin.routing.filter.allSources")}</option>
          {SOURCES.map((s) => <option key={s} value={s}>{sourceLabel(s)}</option>)}
        </select>
        <select value={status} aria-label={t("admin.routing.filter.statusAria")} onChange={(e) => setStatus(e.target.value)}>
          <option value="">{t("admin.routing.filter.anyStatus")}</option>
          {STATUS_IDS.map((id) => <option key={id} value={id}>{t(`admin.routing.status.${id}` as I18nKey)}</option>)}
        </select>
      </div>

      {error && <div className="banner">{error}</div>}

      {items.length === 0 ? (
        loading ? <Skeleton style={{ height: 34 }} /> : !error && <EmptyState message={t("admin.routing.noneRecorded")} />
      ) : (
        <table>
          <thead>
            <tr><th>{t("admin.routing.col.when")}</th><th>{t("admin.routing.col.user")}</th><th>{t("admin.routing.col.model")}</th><th>{t("admin.routing.col.source")}</th><th>{t("admin.routing.col.attempts")}</th><th>{t("admin.routing.col.est")}</th><th>{t("admin.routing.col.actual")}</th><th>{t("admin.routing.col.status")}</th></tr>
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
                    <td className="muted">{d.ts ? fmtDateTime(d.ts) : "—"}</td>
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
          {loading ? t("common.loading") : t("admin.routing.loadMore")}
        </button>
      )}
    </div>
  );
}

function DecisionDetail({ d }: { d: RoutingDecision }) {
  const { t } = useT();
  const req = reasoningWord(d.reasoning_requested) || d.reasoning_requested || "—";
  const eff = reasoningWord(d.reasoning_effective) || d.reasoning_effective || "—";
  const rows: [string, string][] = [
    [t("admin.routing.detail.requested"), d.requested || "—"],
    [t("admin.routing.detail.policy"), [d.policy && strategyLabel(d.policy), d.tier, d.domain].filter(Boolean).join(" · ") || "—"],
    [t("admin.routing.detail.reasoning"), t("admin.routing.detail.reasoningValue", { req, eff })],
    [t("admin.routing.detail.upstream"), [d.upstream_model, d.provider_id].filter(Boolean).join(" @ ") || "—"],
    [t("admin.routing.detail.fallback"), d.fallback_model || "—"],
    [t("admin.routing.detail.latency"), d.latency_ms == null ? "—" : t("admin.routing.ms", { v: fmtNumber(d.latency_ms) })],
  ];
  if (d.http_status != null && d.http_status >= 400) rows.push(["HTTP", String(d.http_status)]);
  if (d.classifier) {
    const other = d.classifier_shadow_tier;
    rows.push([
      t("admin.routing.detail.classifier"),
      `${d.classifier} · ${d.classifier_tier || d.tier || "—"}${
        other ? ` · ${t("admin.routing.detail.heuristic", { tier: other })}${other === (d.classifier_tier || d.tier) ? "" : ` ${t("admin.routing.detail.diverges")}`}` : ""
      }`,
    ]);
  }
  if (d.shadow_model) rows.push([t("admin.routing.detail.shadow"), `${d.shadow_model}${d.shadow_policy ? ` (${strategyLabel(d.shadow_policy)})` : ""}`]);
  const ranked = [...d.candidates].sort((a, b) => Number(!!a.discarded) - Number(!!b.discarded) || (b.score ?? 0) - (a.score ?? 0));
  return (
    <>
      <dl>
        {rows.map(([k, v]) => (<Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>))}
      </dl>
      <strong>{t("admin.routing.detail.candidates")}</strong>
      {ranked.length === 0 ? (
        <p className="muted">{t("admin.routing.detail.noCandidates")}</p>
      ) : (
        <ol>
          {ranked.map((c, i) => (
            <li key={`${c.model}-${i}`} className={c.discarded ? "discarded" : undefined}>
              {c.model}
              {c.score != null && <> · {fmtNumber(c.score, { maximumFractionDigits: 3 })}</>}
              {c.discarded ? <> · {typeof c.discarded === "string" ? t("admin.routing.detail.discardedWhy", { why: c.discarded }) : c.reason ? t("admin.routing.detail.discardedWhy", { why: c.reason }) : t("admin.routing.detail.discarded")}</> : null}
            </li>
          ))}
        </ol>
      )}
    </>
  );
}
