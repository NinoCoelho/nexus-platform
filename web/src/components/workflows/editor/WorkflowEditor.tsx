// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";
import { Combobox } from "../../Popover";
import { api } from "../../../api";
import { listModelCatalog, strategyLabel } from "../../../apiModels";
import { ConfirmDialog, toast } from "../../ui";
import { useConfirm } from "../../../hooks/useConfirm";
import {
  NotFoundError, ValidationFailed, workflows, type CatalogAction, type Connector, type RecommendedMcp, type RunStatus, type TriggerDef,
  type WorkflowDetail, type WorkflowSummary,
} from "../api";
import { type Link, type WfDoc, releasedSteps, removeDep, removeStage, setHandler, setStageField, stagesOf, unlinkError } from "../canvasModel.ts";
import { CodeModal } from "./CodeModal";
import FlowCanvas, { type Selection } from "./FlowCanvas";
import { StepDrawer } from "./StepDrawer";
import { SessionViewer } from "./SessionViewer";
import { botOptions, stageSessionId, type BotLite } from "./agentSession.ts";
import { RunPanel } from "./RunPanel";
import { StepPicker } from "./StepPicker";
import { TriggerPicker } from "./TriggerPicker";
import { TestDialog, type TestSample } from "./TestDialog";
import { TriggerDrawer } from "./TriggerDrawer";
import type { Widgets } from "./SchemaForm";
import {
  addStageWith, addTrigger, hNew, hPush, hRedo, hUndo, insertAtStart, insertBetween, removeStageClean, removeTrigger,
  deleteWorkflow, renameStageClean, triggersOf, type History,
} from "./editorModel.ts";
import { payloadsFor } from "./catalogModel.ts";
import { executableState } from "./variables.ts";
import { stageFromBinding } from "./schema.ts";
import "../../../styles/editor.css";

const ACTIVE = new Set(["RUNNING", "PENDING"]);
type PickerState = { from: string | null; to: string | null } | null; // null from = first step

interface Props {
  id: string;
  onBack: () => void;
  /** New workflow not yet saved: lives only in memory until the first Save (the validator rejects zero steps). */
  draft?: WfDoc;
}

export default function WorkflowEditor({ id, onBack, draft }: Props) {
  const { t } = useT();
  const [wf, setWf] = useState<WorkflowDetail | null>(null);
  const [hist, setHist] = useState<History<WfDoc | null>>(hNew<WfDoc | null>(draft ?? null));
  const [baseline, setBaseline] = useState("");
  const [yaml, setYaml] = useState("");
  const [problems, setProblems] = useState<string[]>([]);
  const [parseErrors, setParseErrors] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [catalog, setCatalog] = useState<Connector[]>([]);
  const [recMcp, setRecMcp] = useState<RecommendedMcp[]>([]);
  const [trigCat, setTrigCat] = useState<Record<string, TriggerDef>>({});
  const [all, setAll] = useState<WorkflowSummary[]>([]);
  const [sel, setSel] = useState<Selection>(null);
  const [picker, setPicker] = useState<PickerState>(null);
  const [code, setCode] = useState(false);
  const [del, setDel] = useState(false);
  const [confirm, confirmEl] = useConfirm();
  const [trigMenu, setTrigMenu] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [run, setRun] = useState<RunStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const [viewStage, setViewStage] = useState<string | null>(null);
  const [bots, setBots] = useState<BotLite[]>([]);
  const [testing, setTesting] = useState(false);
  /** Target step of "Test this step" (opens the TestDialog in isolated mode). */
  const [stageTest, setStageTest] = useState<string | null>(null);
  /** ▶ on the trigger: opens the TestDialog for the trigger sample only. */
  const [trigTest, setTrigTest] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [panel, setPanel] = useState(false);
  const doc = hist.present;
  const dirty = doc !== null && JSON.stringify(doc) !== baseline;

  const reload = useCallback(async () => {
    const d = await workflows.get(id);
    setWf(d);
    return d;
  }, [id]);

  // first load: definition (YAML -> document through the server) + catalogs
  useEffect(() => {
    let stop = false;
    (async () => {
      try {
        const [d, cat, tc, list] = await Promise.all([draft ? null : workflows.get(id), workflows.connectors(), workflows.triggerCatalog(), workflows.list()]);
        if (stop) return;
        setCatalog(cat.list); setRecMcp(cat.recommended); setTrigCat(tc); setAll(list);
        if (!d) return; // draft: the document is already in the history, baseline stays empty (= unsaved)
        setWf(d);
        const p = await workflows.parse(d.yaml);
        if (stop) return;
        setYaml(d.yaml);
        if (p.ok && p.doc) { setHist(hNew(p.doc as WfDoc)); setBaseline(JSON.stringify(p.doc)); setProblems(p.errors); }
        else setParseErrors(p.errors);
      } catch (e) { if (!stop) setError(errorMessage(e)); }
    })();
    return () => { stop = true; };
  }, [id, draft]);

  // canonical YAML + validator problems for the current document (debounced; last answer wins)
  const seq = useRef(0);
  useEffect(() => {
    if (!doc) return;
    const n = ++seq.current;
    const timer = setTimeout(() => {
      workflows.render(doc).then((r) => { if (n === seq.current) { setYaml(r.yaml); setProblems(r.errors); } }).catch((e) => setError(errorMessage(e)));
    }, 250);
    return () => clearTimeout(timer);
  }, [doc]);

  // follow the selected run until it ends
  useEffect(() => {
    if (!runId) { setRun(null); return; }
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const r = await workflows.runStatus(runId);
        if (stop) return;
        setRun(r);
        if (ACTIVE.has(r.status)) timer = setTimeout(() => void tick(), 1500); else void reload();
      } catch (e) { if (!stop) setError(errorMessage(e)); }
    };
    void tick();
    return () => { stop = true; clearTimeout(timer); };
  }, [runId, reload]);

  const commit = useCallback((next: WfDoc) => setHist((h) => hPush(h, next)), []);
  const guard = async (fn: () => Promise<void>) => { setError(""); try { await fn(); } catch (e) { setError(errorMessage(e)); } };

  // Tell what the workflow changes and let the person decide, once per visit.
  const offered = useRef(false);
  const offerAuto = useCallback(async (d: WorkflowDetail) => {
    if (offered.current || !d.writes?.length || d.auto_approve || d.scheduled_yolo) return;
    offered.current = true;
    const steps = d.writes.map((s) => `• ${s.stage}: ${s.kind === "write" ? s.what : t("workflows.auto.maybe", { what: s.what })}`).join("\n");
    if (!(await confirm({ title: t("workflows.auto.title"), message: `${t("workflows.auto.ask")}\n\n${steps}`, confirmLabel: t("workflows.auto.enable"), destructive: false }))) return;
    await workflows.setAutoApprove(id, true);
    await reload();
  }, [confirm, id, reload, t]);
  const toggleAuto = (on: boolean) => guard(async () => { await workflows.setAutoApprove(id, on); await reload(); });

  const save = useCallback(async (): Promise<boolean> => {
    if (!doc) return false;
    setSaving(true); setError("");
    try {
      const r = await workflows.render(doc);
      await workflows.save(id, r.yaml);
      setYaml(r.yaml); setBaseline(JSON.stringify(doc)); setProblems([]);
      const saved = await reload();
      toast(t("workflows.ed.bar.saved"), "success");
      void offerAuto(saved).catch((e) => setError(errorMessage(e)));
      return true;
    } catch (e) {
      if (e instanceof ValidationFailed) setProblems(e.errors); else setError(errorMessage(e));
      return false;
    } finally { setSaving(false); }
  }, [doc, id, reload, offerAuto, t]);

  /** Never saved: the workflow exists only in this screen, there is nothing to delete or reload. */
  const unsavedDraft = !!draft && !baseline;

  const removeWorkflow = () => guard(async () => {
    await deleteWorkflow(!unsavedDraft, () => workflows.remove(id), (e) => e instanceof NotFoundError);
    onBack();
  });

  const discard = () => { void guard(async () => {
    const d = await reload();
    const p = await workflows.parse(d.yaml);
    if (p.ok && p.doc) { setHist(hNew(p.doc as WfDoc)); setBaseline(JSON.stringify(p.doc)); setSel(null); }
  }); };
  const askRevert = async () => {
    if (await confirm({ title: t("workflows.canvas.revert"), message: t("workflows.confirmRevert"), confirmLabel: t("workflows.canvas.revert") })) discard();
  };

  // one question at a time: a second Delete press while it is open is ignored
  const asking = useRef(false);
  const askRemove = async (ids: string[], links: Link[] = []) => {
    if (asking.current || !doc) return false;
    asking.current = true;
    const names = ids.map((n) => {
      if (!n.startsWith("@trigger:")) return n;
      const type = triggersOf(doc)[Number(n.split(":")[1])]?.type ?? "";
      return trigCat[type]?.label ?? type;
    });
    // a step left with no dependency starts together with the trigger: say so before it happens
    const starts = [...new Set(links.filter((l) => !l.error).map((l) => l.to))].filter((to) =>
      stagesOf(doc).find((s) => s.id === to)?.run_after?.every((d) => links.some((l) => l.from === d && l.to === to)));
    // removing a handler (or the line from it) would move its error steps into the normal flow
    const without = links.reduce((d, l) => (l.error ? unlinkError(d, l.from, l.to) : removeDep(d, l.from, l.to)), ids.reduce(removeStage, doc));
    const freed = releasedSteps(stagesOf(doc), stagesOf(without));
    const warn = freed.length ? ` ${t("workflows.ed.canvas.released", { steps: freed.join(", ") })}` : "";
    const title = ids.length ? t("workflows.ed.removeTitle") : t("workflows.ed.canvas.removeLink");
    const message = ids.length ? t("workflows.ed.removeConfirm", { name: names.join(", ") })
      : [t("workflows.ed.canvas.removeLinkConfirm", { links: links.map((l) => `${l.from} → ${l.to}${l.error ? ` (${t("workflows.ed.canvas.onError")})` : ""}`).join(", ") }),
        ...(starts.length ? [t("workflows.ed.canvas.becomesStart", { steps: starts.join(", ") })] : [])].join(" ");
    try {
      return await confirm({ title, message: message + warn, confirmLabel: title });
    } finally { asking.current = false; }
  };

  const stopHandling = async (sid: string) => {
    if (!doc) return;
    const next = setHandler(doc, sid, undefined);
    const freed = releasedSteps(stagesOf(doc), stagesOf(next));
    const title = t("workflows.ed.step.stopHandling");
    if (await confirm({ title, message: t("workflows.ed.canvas.released", { steps: freed.join(", ") }), confirmLabel: title })) commit(next);
  };

  const runTest = (sample: TestSample) => guard(async () => {
    setTesting(false);
    if (trigTest) { setTrigTest(false); await execTrigger(sample); return; }
    const only = stageTest;
    setStageTest(null);
    if (dirty && !(await save())) return;
    const r = only
      ? await workflows.runStage(id, only, sample)
      : await workflows.run(id, sample.input, { event: sample.event, body: sample.body });
    setRunId(r.run_id);
    setPanel(true);
    setSel(only ? { kind: "stage", id: only } : null);
  });
  // ---- ▶ execute step / trigger (incremental build) ----
  const runActive = !!run && ACTIVE.has(run.status);
  const execTrigger = async (sample: TestSample) => {
    setExecuting(true);
    try {
      if (dirty && !(await save())) return; // same as TestDialog: the backend runs the saved definition
      const r = await workflows.testTrigger(id, sample);
      setRunId(r.run_id); setPanel(true);
    } finally { setExecuting(false); }
  };
  const onExecute = (nid: string) => guard(async () => {
    if (nid.startsWith("@trigger:")) {
      const ps = doc ? payloadsFor(doc, trigCat) : [];
      if (ps.every((p) => Object.keys(p.sample ?? {}).length === 0)) { await execTrigger({ input: {} }); return; }
      setTrigTest(true);
      return;
    }
    if (!doc || !runId) return;
    setExecuting(true);
    try {
      if (dirty && !(await save())) return;
      const r = await workflows.testStage(id, nid, {}, runId);
      setRunId(r.run_id); setPanel(true);
    } finally { setExecuting(false); }
  });
  const canExecute = (nid: string) => (nid.startsWith("@trigger:") || !doc
    ? { ok: true, reason: null, missing: [] as string[] }
    : executableState(stagesOf(doc), nid, run));
  const toggle = () => guard(async () => {
    if (!wf) return;
    await workflows.setEnabled(id, !wf.enabled);
    const d = await reload();
    if (d.enabled) await offerAuto(d);
  });
  const answer = (ok: boolean) => guard(async () => { if (runId) { await workflows.resume(runId, { ok }); setRun(await workflows.runStatus(runId)); } });

  // ---- adding steps ----
  const onPick = (_c: Connector, a: CatalogAction) => {
    if (!doc || !picker) return;
    const fields = stageFromBinding(a.binding, a.schema);
    if (a.binding.type === "wait") fields.seconds = 60;
    const { from, to } = picker;
    let r: { doc: WfDoc; id: string };
    if (from && !from.startsWith("@trigger:") && to) r = insertBetween(doc, from, to, fields);
    else if (from && !from.startsWith("@trigger:")) r = addStageWith(doc, fields, from);
    else if (to) { // trigger -> first step `to`: the new step goes in between
      const base = addStageWith(doc, fields);
      r = { id: base.id, doc: setStageField(base.doc, to, "run_after", [base.id]) };
    } else r = stagesOf(doc).length ? insertAtStart(doc, fields) : addStageWith(doc, fields);
    commit(r.doc);
    setPicker(null);
    setSel({ kind: "stage", id: r.id });
  };

  useEffect(() => { api<BotLite[]>("GET", "/api/bots").then((b) => setBots(Array.isArray(b) ? b : [])).catch(() => setBots([])); }, []);

  // Models/strategies the agent stage can pin (same catalog the chat picker uses).
  const [modelOpts, setModelOpts] = useState<{ value: string; label: string; hint?: string }[]>([]);
  useEffect(() => {
    listModelCatalog().then((c) => setModelOpts([
      ...c.strategies.map((sid) => ({ value: `strategy:${sid}`, label: strategyLabel(sid), hint: "strategy" })),
      ...c.models.map((m) => ({ value: m.name, label: m.name })),
    ])).catch(() => setModelOpts([]));
  }, []);

  const widgets: Widgets = useMemo(() => ({
    model: ({ value, onChange, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} allowCustom onChange={(v) => onChange(v || undefined)}
        options={[{ value: "", label: t("workflows.ed.step.modelDefault") }, ...modelOpts]} />
    ),
    reasoning: ({ value, onChange, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} onChange={(v) => onChange(v || undefined)}
        options={[
          { value: "", label: t("workflows.ed.step.reasoningDefault") },
          ...["auto", "off", "low", "medium", "high", "max"].map((l) => ({ value: l, label: l })),
        ]} />
    ),
    bot: ({ value, onChange, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} onChange={(v) => onChange(v || undefined)}
        options={botOptions(bots, t("workflows.ed.step.botDefault"))} />
    ),
    workflow: ({ value, onChange, label }) => (
      <Combobox aria-label={label} value={String(value ?? "")} allowCustom onChange={(v) => onChange(v || undefined)}
        options={all.filter((w) => w.id !== id).map((w) => ({ value: w.id, label: w.name || w.id, hint: w.id }))} />
    ),
    // plain textarea, no variable picker: `${...}` is never expanded in code, data comes through `inputs`
    code: ({ value, onChange, label }) => (
      <textarea aria-label={label} className="input textarea mono" rows={12} spellCheck={false} value={String(value ?? "")}
        onChange={(e) => onChange(e.target.value || undefined)} />
    ),
  }), [all, id, bots, modelOpts, t]);

  // ---- keyboard: Ctrl/Cmd+S, Ctrl/Cmd+Z, Shift+Ctrl/Cmd+Z / Y ----
  // on the document (not the wrapper): after clicking the canvas the focus sits on <body>
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || document.querySelector(".dialog-backdrop")) return;
      const typing = (e.target as HTMLElement | null)?.closest?.("input, textarea, select, [contenteditable='true']");
      const k = e.key.toLowerCase();
      if (k === "s") { e.preventDefault(); if (dirty) void save(); }
      else if (k === "z" && !typing) { e.preventDefault(); setHist((h) => (e.shiftKey ? hRedo(h) : hUndo(h))); }
      else if (k === "y" && !typing) { e.preventDefault(); setHist((h) => hRedo(h)); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [dirty, save]);


  return (
    <div className="wf wfe">
      <header className="wfe-bar">
        <Button variant="ghost" size="compact" onClick={onBack}>{t("workflows.back")}</Button>
        <input className="wfe-name" aria-label={t("workflows.ed.bar.name")} value={String(doc?.name ?? "")} placeholder={id} disabled={!doc}
          onChange={(e) => { if (doc) commit(setName(doc, e.target.value)); }} />
        <span className="wf-code wfe-id">{id}</span>
        {dirty && <span className="wfe-unsaved">{t("workflows.ed.bar.unsaved")}</span>}
        <span className="wfe-spacer" />
        <Button size="compact" variant="ghost" onClick={() => setHist(hUndo)} disabled={!hist.past.length} aria-label={t("workflows.ed.bar.undo")} title={t("workflows.ed.bar.undo")}>↶</Button>
        <Button size="compact" variant="ghost" onClick={() => setHist(hRedo)} disabled={!hist.future.length} aria-label={t("workflows.ed.bar.redo")} title={t("workflows.ed.bar.redo")}>↷</Button>
        <Button size="compact" onClick={() => setTrigMenu(true)} disabled={!doc}>+ {t("workflows.ed.bar.addTrigger")}</Button>
        <Button size="compact" onClick={() => setPanel((o) => !o)} aria-expanded={panel}>{t("workflows.runs")}{wf?.runs.length ? ` (${wf.runs.length})` : ""}</Button>
        <Button size="compact" onClick={() => setCode(true)}>{t("workflows.ed.bar.code")}</Button>
        <Button size="compact" onClick={() => void askRevert()} disabled={!dirty || unsavedDraft}>{t("workflows.canvas.revert")}</Button>
        <Button size="compact" variant="primary" onClick={() => void save()} disabled={!dirty || saving}>{t("workflows.save")}</Button>
        {wf && <Button size="compact" onClick={() => void toggle()} disabled={dirty}>{wf.enabled ? t("workflows.disable") : t("workflows.enable")}</Button>}
        {wf && (!!wf.writes?.length || wf.auto_approve) && (
          <label className="wfe-auto" title={t(wf.scheduled_yolo ? "workflows.auto.byYolo" : "workflows.auto.help")}>
            <input type="checkbox" checked={!!(wf.auto_approve || wf.scheduled_yolo)} disabled={!!wf.scheduled_yolo}
              onChange={(e) => void toggleAuto(e.target.checked)} />
            {t("workflows.auto.title")}
          </label>
        )}
        <Button size="compact" variant="primary" onClick={() => setTesting(true)} disabled={!doc || problems.length > 0}>{t("workflows.ed.test.button")}</Button>
        <Button size="compact" variant="destructive" onClick={() => setDel(true)}>{t("workflows.delete")}</Button>
      </header>
      {error && <p className="wf-banner err" role="alert">{error}</p>}
      {parseErrors.length > 0 && !doc && (
        <div className="wf-banner err" role="alert">
          <p>{t("workflows.ed.bar.unparsable")}</p><ul className="wf-errors">{parseErrors.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </div>
      )}
      <div className="wfe-body">
        <div className="wfe-canvas">
          {doc && (
            <FlowCanvas doc={doc} catalog={catalog} triggerCatalog={trigCat} selection={sel} run={run} problems={problems}
              onSelect={setSel} onChange={commit} confirmRemove={askRemove}
              onViewSession={setViewStage} onAnswer={(ok) => void answer(ok)} onExecute={(nid) => void onExecute(nid)} canExecute={canExecute} busy={executing || runActive}
              onAddAfter={(sid) => setPicker({ from: sid, to: null })} onInsert={(from, to) => setPicker({ from, to })} />
          )}
        </div>
        {doc && sel?.kind === "stage" && (
          <StepDrawer key={sel.id} doc={doc} stageId={sel.id} catalog={catalog} triggerCatalog={trigCat} run={run} widgets={widgets} problems={problems}
            onChange={commit} onViewSession={setViewStage} onClose={() => setSel(null)} onStopHandling={(sid) => void stopHandling(sid)} onTestStage={(sid) => setStageTest(sid)}
            onRename={(from, to) => { const n = renameStageClean(doc, from, to); if (n) { commit(n); setSel({ kind: "stage", id: to }); } }}
            onDelete={async (sid) => { if (await askRemove([sid])) { commit(removeStageClean(doc, sid)); setSel(null); } }} />
        )}
        {doc && sel?.kind === "trigger" && triggersOf(doc)[sel.index] && (
          <TriggerDrawer key={`t${sel.index}`} doc={doc} index={sel.index} workflowId={id} triggerCatalog={trigCat} all={all}
            webhookPath={wf?.webhook_path ?? null} enabled={!!wf?.enabled} dirty={dirty} onChange={commit} onClose={() => setSel(null)}
            onRemove={async (i) => { if (await askRemove([`@trigger:${i}`])) { commit(removeTrigger(doc, i)); setSel(null); } }}
            onRotated={(p) => setWf((w) => (w ? { ...w, webhook_path: p } : w))} />
        )}
      </div>
      {viewStage && stageSessionId(run?.stages[viewStage]) && (
        <SessionViewer sessionId={stageSessionId(run?.stages[viewStage])!} live={run?.stages[viewStage]?.status === "RUNNING"}
          bot={bots.find((b) => b.id === (run?.stages[viewStage]?.output as { bot?: string } | undefined)?.bot)?.name}
          onClose={() => setViewStage(null)} />
      )}
      {panel && <RunPanel runs={wf?.runs ?? []} selected={runId} run={run} onSelect={setRunId} />}
      {problems.length > 0 && doc && (
        <details className="wfe-problems"><summary>{t("workflows.ed.bar.problems", { n: problems.length })}</summary>
          <ul className="wf-errors">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul></details>
      )}
      {doc && <TestDialog open={testing || stageTest !== null || trigTest} doc={doc} catalog={catalog} triggerCatalog={trigCat} dirty={dirty} stage={stageTest} triggerOnly={trigTest}
        onRun={(s) => void runTest(s)} onClose={() => { setTesting(false); setStageTest(null); setTrigTest(false); }} />}
      <TriggerPicker open={trigMenu} triggerCatalog={trigCat} onClose={() => setTrigMenu(false)}
        onPick={(k) => { if (doc) { const next = addTrigger(doc, k); commit(next); setSel({ kind: "trigger", index: triggersOf(next).length - 1 }); } setTrigMenu(false); }} />
      <StepPicker open={picker !== null} catalog={catalog} recommended={recMcp} onPick={onPick} onClose={() => setPicker(null)} />
      <CodeModal open={code} yaml={yaml} onApply={(d) => { commit(d); setSel(null); }} onClose={() => setCode(false)} />
      <ConfirmDialog open={del} title={t("workflows.delete")} message={t(unsavedDraft ? "workflows.confirmDiscardDraft" : "workflows.confirmDelete")} confirmLabel={t("workflows.delete")} destructive
        onConfirm={() => { setDel(false); void removeWorkflow(); }} onClose={() => setDel(false)} />
      {confirmEl}
    </div>
  );
}

/** Display name; empty removes the key (the id is the fallback). */
function setName(doc: WfDoc, name: string): WfDoc {
  const next = { ...doc };
  if (name) next.name = name; else delete next.name;
  return next;
}
