import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { ConfirmDialog } from "../components/ui";
import {
  FeatureDisabledError, NEW_TEMPLATE, ValidationFailed, workflows,
  type RunStatus, type WorkflowDetail, type WorkflowSummary,
} from "../components/workflows/api";
import type { WfDoc } from "../components/workflows/canvasModel";
import WorkflowCanvas from "../components/workflows/WorkflowCanvas";
import { errorMessage, useT } from "../i18n";
import "../styles/workflows.css";

const ID_RE = /^[a-z][a-z0-9_-]{0,63}$/;
const ACTIVE = new Set(["RUNNING", "PENDING"]);

export default function Workflows() {
  const { t } = useT();
  const [items, setItems] = useState<WorkflowSummary[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState("");
  const [newId, setNewId] = useState("");

  const refresh = useCallback(async () => {
    try {
      setItems(await workflows.list());
      setDenied(false);
    } catch (e) {
      if (e instanceof FeatureDisabledError) setDenied(true);
      else setError(errorMessage(e));
    } finally { setLoaded(true); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function create() {
    const id = newId.trim();
    if (!ID_RE.test(id)) { setError(t("workflows.newPlaceholder")); return; }
    setError("");
    try {
      await workflows.save(id, NEW_TEMPLATE(id));
      setNewId("");
      await refresh();
      setOpen(id);
    } catch (e) { setError(errorMessage(e)); }
  }

  if (open) {
    return <Detail key={open} id={open} onBack={() => { setOpen(null); void refresh(); }} />;
  }

  return (
    <div className="wf">
      <header className="wf-head"><h2 className="wf-title">{t("workflows.title")}</h2></header>
      {denied && <p className="wf-note">{t("workflows.disabledGroup")}</p>}
      {!denied && (
        <>
          <form className="wf-create" onSubmit={(e) => { e.preventDefault(); void create(); }}>
            <Input aria-label={t("workflows.new")} placeholder={t("workflows.newPlaceholder")} value={newId} onChange={(e) => setNewId(e.target.value)} />
            <Button type="submit" variant="primary" size="compact" disabled={!newId.trim()}>{t("workflows.create")}</Button>
          </form>
          {error && <p className="wf-banner err" role="alert">{error}</p>}
          {loaded && items.length === 0 && <p className="wf-note">{t("workflows.empty")}</p>}
          <ul className="wf-list">
            {items.map((w) => (
              <li key={w.id}>
                <button type="button" className="wf-item" onClick={() => setOpen(w.id)}>
                  <span className="wf-item-id">{w.name || w.id}</span>
                  {!w.valid ? <span className="wf-badge bad">{t("workflows.invalid")}</span>
                    : <span className={`wf-badge ${w.enabled ? "" : "off"}`}>{w.enabled ? t("workflows.enabled") : t("workflows.inactive")}</span>}
                  <span className="wf-item-meta">
                    {w.valid && `${t("workflows.stages", { n: w.stages ?? 0 })}${w.triggers?.length ? ` · ${w.triggers.join(", ")}` : ""}`}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function Detail({ id, onBack }: { id: string; onBack: () => void }) {
  const { t } = useT();
  const [wf, setWf] = useState<WorkflowDetail | null>(null);
  const [text, setText] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const [run, setRun] = useState<RunStatus | null>(null);
  const [del, setDel] = useState(false);
  const [doc, setDoc] = useState<WfDoc | null>(null);
  const [parseErrors, setParseErrors] = useState<string[]>([]);
  const [problems, setProblems] = useState<string[]>([]);
  const rendered = useRef("");   // YAML que o próprio canvas gerou: já está refletido em `doc`
  const renderSeq = useRef(0);   // só a última edição do canvas vale (respostas podem chegar fora de ordem)

  const load = useCallback(async () => {
    try {
      const d = await workflows.get(id);
      setWf(d);
      setText((cur) => cur || d.yaml);
    } catch (e) { setError(errorMessage(e)); }
  }, [id]);
  useEffect(() => { void load(); }, [load]);

  // YAML (digitado ou carregado) -> documento do canvas.
  useEffect(() => {
    if (!text || text === rendered.current) return;
    let stop = false;
    const timer = setTimeout(async () => {
      try {
        const r = await workflows.parse(text);
        if (stop) return;
        setDoc(r.ok ? (r.doc as WfDoc) : null);
        setParseErrors(r.ok ? [] : r.errors);
        setProblems(r.ok ? r.errors : []);
      } catch (e) { if (!stop) setError(errorMessage(e)); }
    }, 300);
    return () => { stop = true; clearTimeout(timer); };
  }, [text]);

  // Edição no canvas -> YAML canônico (o texto vira "alterado"; só grava ao salvar).
  const onCanvas = (next: WfDoc) => {
    setDoc(next);
    const seq = ++renderSeq.current;
    void workflows.render(next).then((r) => {
      if (seq !== renderSeq.current) return;
      rendered.current = r.yaml;
      setText(r.yaml);
      setProblems(r.errors);
    }).catch((e) => setError(errorMessage(e)));
  };
  const revert = () => { if (wf) { rendered.current = ""; renderSeq.current++; setText(wf.yaml); setErrors([]); setInfo(""); } };

  // Acompanha a execução selecionada enquanto ela não termina.
  useEffect(() => {
    if (!runId) { setRun(null); return; }
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const r = await workflows.runStatus(runId);
        if (stop) return;
        setRun(r);
        if (ACTIVE.has(r.status)) timer = setTimeout(() => void tick(), 1500);
        else void load();
      } catch (e) { if (!stop) setError(errorMessage(e)); }
    };
    void tick();
    return () => { stop = true; clearTimeout(timer); };
  }, [runId, load]);

  const guard = async (fn: () => Promise<void>) => {
    setError(""); setInfo("");
    try { await fn(); } catch (e) { setError(errorMessage(e)); }
  };

  const validate = () => guard(async () => {
    const r = await workflows.validate(text);
    setErrors(r.errors);
    if (r.ok) setInfo(t("workflows.validOk"));
  });
  const save = () => guard(async () => {
    try {
      await workflows.save(id, text);
      setErrors([]); setInfo(t("workflows.save"));
      await load();
    } catch (e) {
      if (e instanceof ValidationFailed) setErrors(e.errors); else throw e;
    }
  });
  const toggle = () => guard(async () => { if (wf) { await workflows.setEnabled(id, !wf.enabled); await load(); } });
  const runNow = () => guard(async () => { const r = await workflows.run(id); setRunId(r.run_id); });
  const answer = (ok: boolean) => guard(async () => {
    if (!runId) return;
    await workflows.resume(runId, { ok });
    setRun(await workflows.runStatus(runId));
  });

  const paused = run && Object.values(run.stages).some((s) => s.status === "PAUSED");
  const dirty = wf !== null && text !== wf.yaml;

  return (
    <div className="wf">
      <header className="wf-head">
        <Button variant="ghost" size="compact" onClick={onBack}>{t("workflows.back")}</Button>
        <h2 className="wf-title">{id}</h2>
        {wf && <Button size="compact" onClick={() => void toggle()}>{wf.enabled ? t("workflows.disable") : t("workflows.enable")}</Button>}
        <Button size="compact" variant="primary" onClick={() => void runNow()} disabled={dirty}>{t("workflows.run")}</Button>
        <Button size="compact" variant="destructive" onClick={() => setDel(true)}>{t("workflows.delete")}</Button>
      </header>
      {error && <p className="wf-banner err" role="alert">{error}</p>}
      {info && <p className="wf-banner ok">{info}</p>}
      {wf?.webhook_path && wf.enabled && (
        <p className="wf-banner">{t("workflows.webhook")}: <span className="wf-code">{wf.webhook_path}</span></p>
      )}
      <div className="wf-detail">
        <section className="wf-col">
          <h3 className="wf-h">{t("workflows.yaml")}</h3>
          <textarea className="wf-yaml" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} aria-label={t("workflows.yaml")} />
          <div className="wf-actions">
            <Button size="compact" onClick={() => void validate()}>{t("workflows.validate")}</Button>
            <Button size="compact" variant="primary" onClick={() => void save()} disabled={!dirty}>{t("workflows.save")}</Button>
            <Button size="compact" onClick={revert} disabled={!dirty}>{t("workflows.canvas.revert")}</Button>
          </div>
          {errors.length > 0 && <ul className="wf-errors">{errors.map((m, i) => <li key={i}>{m}</li>)}</ul>}
        </section>
        <section className="wf-col">
          <h3 className="wf-h">{t("workflows.graph")}</h3>
          <div className="wf-graph">
            <WorkflowCanvas doc={doc} parseErrors={parseErrors} problems={problems} run={run} onChange={onCanvas} />
          </div>
          {paused && (
            <div className="wf-actions">
              <span>{t("workflows.gatePaused")}</span>
              <Button size="compact" variant="primary" onClick={() => void answer(true)}>{t("workflows.approve")}</Button>
              <Button size="compact" onClick={() => void answer(false)}>{t("workflows.reject")}</Button>
            </div>
          )}
          <h3 className="wf-h">{t("workflows.runs")}</h3>
          {wf && wf.runs.length === 0 && <p className="wf-note">{t("workflows.noRuns")}</p>}
          <ul className="wf-runs">
            {wf?.runs.map((r) => (
              <li key={r.id}>
                <button type="button" className="wf-run" aria-pressed={runId === r.id} onClick={() => setRunId(r.id)}>
                  <span className="wf-code">{r.id.slice(0, 8)}</span>
                  <span>{new Date(r.created_at).toLocaleString()}</span>
                  <span className="wf-run-status">{t(`workflows.status.${r.status}` as never)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      </div>
      <ConfirmDialog
        open={del}
        title={t("workflows.delete")}
        message={t("workflows.confirmDelete")}
        confirmLabel={t("workflows.delete")}
        destructive
        onConfirm={() => { setDel(false); void guard(async () => { await workflows.remove(id); onBack(); }); }}
        onClose={() => setDel(false)}
      />
    </div>
  );
}
