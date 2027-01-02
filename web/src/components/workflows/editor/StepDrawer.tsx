// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useMemo, useState } from "react";
import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { Drawer } from "../../Drawer";
import { Tabs } from "../../Tabs";
import type { CatalogAction, Connector, RunStatus } from "../api";
import { type StageDoc, type WfDoc, ID_RE, errorBranch, linkError, setHandler, setRetry, setStageField, stagesOf, unlinkError } from "../canvasModel.ts";
import { ConditionBuilder } from "./ConditionBuilder";
import { connectorOf, parsePayload } from "./catalogModel.ts";
import { JsonTree } from "./JsonTree";
import { SchemaForm, type Widgets } from "./SchemaForm";
import { renameStageClean } from "./editorModel.ts";
import type { JsonSchema } from "./schema.ts";
import { type Variable, dataSources, stageVariables, triggerVariables, errorVariables } from "./variables.ts";
import { DataMapContext, buildDataMap } from "./dataMap";
import { DataPanel } from "./DataPanel";
import { stageSessionId } from "./agentSession.ts";
import type { TriggerDef } from "../api";
import "../../../styles/editor.css";

interface Props {
  doc: WfDoc;
  stageId: string;
  catalog: Connector[];
  triggerCatalog: Record<string, TriggerDef>;
  run: RunStatus | null;
  widgets: Widgets;
  problems: string[];
  onChange: (doc: WfDoc) => void;
  onRename: (from: string, to: string) => void;
  onDelete: (id: string) => void;
  /** Handler back to an ordinary step (asks first: its error steps would run always). */
  onStopHandling: (id: string) => void;
  onTestStage: (id: string) => void;
  onViewSession: (stageId: string) => void;
  onClose: () => void;
}

const NATIVE_KEYS: Record<string, string[]> = { agent: ["goal", "bot", "model", "reasoning", "choose", "default", "fail_prefix"], gate: ["prompt"], wait: ["seconds"], subflow: ["workflow", "input"], branch: [], python: ["code", "file", "input", "timeout_seconds"] };

export function StepDrawer({ doc, stageId, catalog, triggerCatalog, run, widgets, problems, onChange, onRename, onDelete, onStopHandling, onTestStage, onViewSession, onClose }: Props) {
  const { t } = useT();
  const [tab, setTab] = useState("params");
  const [idDraft, setIdDraft] = useState<string | null>(null);
  const [pinDraft, setPinDraft] = useState<string | null>(null);
  const stages = stagesOf(doc);
  const stage = stages.find((s) => s.id === stageId) as StageDoc | undefined;
  const lastOut = useMemo(() => Object.fromEntries(Object.entries(run?.stages ?? {}).filter(([, v]) => v.output !== undefined).map(([k, v]) => [k, v.output])), [run]);
  const variables = useMemo<Variable[]>(() => [
    ...triggerVariables((doc.triggers ?? []) as { type: string }[], triggerCatalog),
    ...(stage ? stageVariables(stages as never, stage.id, lastOut) : []),
    ...(stage && errorBranch(stages).has(stage.id) ? errorVariables() : []),
  ], [doc, triggerCatalog, stage, lastOut]); // eslint-disable-line react-hooks/exhaustive-deps
  const dataMap = useMemo(() => buildDataMap(stage ? dataSources({
    stages: stages as never, triggers: (doc.triggers ?? []) as { type: string }[], stageId: stage.id, run, triggerCatalog,
  }) : []), [doc, stage, run, triggerCatalog]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!stage) return null;

  const { connector, label } = connectorOf(catalog, stage);
  const action: CatalogAction | undefined = connector?.actions.find((a) => (stage.type === "tool" ? a.binding.tool === stage.tool : stage.type === "mcp_tool" ? a.binding.server === stage.server && a.binding.tool === stage.tool : a.binding.type === stage.type));
  const mine = problems.filter((p) => p.startsWith(`stage ${stage.id}:`));
  const out = run?.stages[stage.id];

  const isTool = stage.type === "tool" || stage.type === "mcp_tool";
  const schema: JsonSchema = action?.schema ?? { type: "object", properties: isTool ? { args: { type: "object", title: "args" } } : {} };
  const value: Record<string, unknown> = isTool
    ? (action ? ((stage.args as Record<string, unknown>) ?? {}) : { args: stage.args })
    : Object.fromEntries((NATIVE_KEYS[stage.type] ?? []).map((k) => [k, stage[k]]));
  const setParams = (next: Record<string, unknown>) => {
    if (isTool) { onChange(setStageField(doc, stage.id, "args", action ? (Object.keys(next).length ? next : undefined) : next.args)); return; }
    let d = doc;
    for (const k of NATIVE_KEYS[stage.type] ?? []) d = setStageField(d, stage.id, k, next[k]);
    onChange(d);
  };
  const choosers = stages.filter((s) => s.type === "agent" && Array.isArray(s.choose) && (s.choose as string[]).length && s.id !== stage.id);
  const addShortcut = (agent: string, labelName: string) => {
    const cond = `payload.outputs.${agent}.choice == '${labelName}'`;
    onChange(setStageField(doc, stage.id, "run_if", stage.run_if ? `${stage.run_if} and ${cond}` : cond));
  };
  const commitId = () => {
    const v = (idDraft ?? stage.id).trim();
    setIdDraft(null);
    if (v !== stage.id && renameStageClean(doc, stage.id, v)) onRename(stage.id, v);
  };

  // ---- error handling ----
  const mode = stage.on_error === undefined ? "none" : stage.on_error === "*" ? "all" : "steps";
  const covered = Array.isArray(stage.on_error) ? stage.on_error : [];
  const canHandle = mode !== "none" || (!stage.run_after?.length && stage.type !== "gate");
  const coverable = stages.filter((s) => s.id !== stage.id && (covered.includes(s.id) || typeof linkError(doc, s.id, stage.id) !== "string"
    || (mode === "all" && typeof linkError(setHandler(doc, stage.id, []), s.id, stage.id) !== "string")));

  // ---- pin: simulated output used by Test in place of the real run ----
  const pin = stage.pin && typeof stage.pin === "object" && !Array.isArray(stage.pin) ? (stage.pin as Record<string, unknown>) : undefined;
  const pinText = pinDraft ?? (pin ? JSON.stringify(pin, null, 2) : "");
  const pinParsed = parsePayload(pinText);
  const applyPin = () => {
    if (!pinParsed.ok) return;
    const v = pinParsed.value as Record<string, unknown>;
    onChange(setStageField(doc, stage.id, "pin", v && Object.keys(v).length ? v : undefined));
    setPinDraft(null);
  };

  return (
    <Drawer open modeless title={<span>{label}<small className="drawer-sub"> {stage.id}</small></span>} onClose={onClose} width={400}
      footer={<Button variant="destructive" size="compact" onClick={() => onDelete(stage.id)}>{t("workflows.ed.step.delete")}</Button>}>
      {mine.length > 0 && <ul className="wf-errors">{mine.map((m, i) => <li key={i}>{m.replace(/^stage [^:]+: /, "")}</li>)}</ul>}
      {action?.description && <p className="help">{action.description}</p>}
      <DataMapContext.Provider value={dataMap}>
      <Tabs label={label} active={tab} onChange={setTab}
        tabs={[{ id: "params", label: t("workflows.ed.step.params") }, { id: "cond", label: t("workflows.ed.step.condition"), badge: stage.run_if ? "•" : undefined },
          { id: "settings", label: t("workflows.ed.step.settings") }, { id: "output", label: t("workflows.ed.step.output") }]}>
        {tab === "params" && (isTool && !action
          ? <p className="help">{t("workflows.ed.step.unknownTool")}</p>
          : null)}
        {(tab === "params" || tab === "cond") && <DataPanel sources={dataMap.sources} onRunUpTo={() => onTestStage(stage.id)} runDisabled={mine.length > 0} />}
        {tab === "params" && <SchemaForm schema={schema} value={value} onChange={setParams} variables={variables} widgets={widgets} />}
        {tab === "cond" && (
          <>
            <ConditionBuilder value={stage.run_if as string | undefined} onChange={(e) => onChange(setStageField(doc, stage.id, "run_if", e))} variables={variables} />
            {choosers.flatMap((c) => (c.choose as string[]).map((l) => (
              <button key={`${c.id}:${l}`} type="button" className="link-btn" onClick={() => addShortcut(c.id, l)}>
                {t("workflows.ed.step.onlyWhen", { step: c.id, label: l })}
              </button>
            )))}
          </>
        )}
        {tab === "settings" && (
          <>
            <div className="field"><label htmlFor="st-onerr">{t("workflows.ed.step.onError")}</label>
              <select id="st-onerr" className="input" value={mode} disabled={!canHandle}
                onChange={(e) => { const v = e.target.value; if (v === "none") onStopHandling(stage.id); else onChange(setHandler(doc, stage.id, v === "all" ? "*" : [])); }}>
                <option value="none">{t("workflows.ed.step.onError.none")}</option>
                <option value="steps">{t("workflows.ed.step.onError.steps")}</option>
                <option value="all">{t("workflows.ed.step.onError.all")}</option>
              </select>
              <span className="help">{t(canHandle ? "workflows.ed.step.onError.hint" : "workflows.ed.step.onError.blocked")}</span></div>
            {mode === "steps" && (
              <div className="field" role="group" aria-label={t("workflows.ed.step.onError.steps")}>
                {coverable.map((s) => (
                  <label key={s.id} className="wfe-row"><input type="checkbox" checked={covered.includes(s.id)}
                    onChange={(e) => { const n = e.target.checked ? linkError(doc, s.id, stage.id) : unlinkError(doc, s.id, stage.id); if (typeof n !== "string") onChange(n); }} />
                    <span className="mono">{s.id}</span></label>
                ))}
              </div>
            )}
            {mode !== "none" && (
              <label className="wfe-row"><input type="checkbox" checked={!!stage.handled}
                onChange={(e) => onChange(setStageField(doc, stage.id, "handled", e.target.checked || undefined))} />
                {t("workflows.ed.step.handled")}</label>
            )}
            <div className="field"><label htmlFor="st-id">{t("workflows.ed.step.id")}</label>
              <input id="st-id" className={`input mono ${idDraft !== null && !ID_RE.test(idDraft) ? "invalid" : ""}`} value={idDraft ?? stage.id}
                onChange={(e) => setIdDraft(e.target.value)} onBlur={commitId} onKeyDown={(e) => e.key === "Enter" && commitId()} />
              <span className="help">{t("workflows.ed.step.idHint")}</span></div>
            <div className="field"><label htmlFor="st-retry">{t("workflows.ed.step.retries")}</label>
              <input id="st-retry" className="input" type="number" min={1} max={10} value={stage.retry?.max_attempts ?? ""}
                onChange={(e) => onChange(setRetry(doc, stage.id, Number(e.target.value) || undefined, stage.retry?.backoff_s))} /></div>
            <div className="field"><label htmlFor="st-back">{t("workflows.ed.step.backoff")}</label>
              <input id="st-back" className="input" type="number" min={0} value={stage.retry?.backoff_s ?? ""}
                onChange={(e) => onChange(setRetry(doc, stage.id, stage.retry?.max_attempts, Number(e.target.value) || undefined))} /></div>
          </>
        )}
        {tab === "output" && (
          <>
            {pin && <div className="wf-banner info" role="status">📌 {t("workflows.ed.step.pin.on")}</div>}
            {action && <p className="help">{t("workflows.ed.step.returns", { keys: action.output_hint })}</p>}
            {out?.error && <p className="error-text">{out.error}</p>}
            {stage.type === "agent" && stageSessionId(out) && (
              <button type="button" className="link-btn" data-session-link onClick={() => onViewSession(stage.id)}>{t("workflows.ed.session.view")}</button>
            )}
            {out?.output !== undefined
              ? <div className="wfx-json"><JsonTree value={out.output} /></div>
              : <p className="help">{t("workflows.ed.step.noOutput")}</p>}
            <div className="field">
              <label htmlFor="st-pin">{t("workflows.ed.step.pin.label")}</label>
              <textarea id="st-pin" className={`input textarea mono ${pinParsed.ok ? "" : "invalid"}`} rows={5} spellCheck={false}
                aria-invalid={!pinParsed.ok || undefined} value={pinText} onChange={(e) => setPinDraft(e.target.value)} />
              <span className="help">{t("workflows.ed.step.pin.hint")}</span>
            </div>
            {!pinParsed.ok && <span className="error-text">{t("workflows.ed.jsonInvalid")}</span>}
            <div className="wfe-row">
              <Button size="compact" onClick={applyPin} disabled={!pinParsed.ok}>{pin ? t("workflows.ed.step.pin.update") : t("workflows.ed.step.pin.set")}</Button>
              {pin && <Button size="compact" variant="ghost" onClick={() => { onChange(setStageField(doc, stage.id, "pin", undefined)); setPinDraft(null); }}>{t("workflows.ed.step.pin.remove")}</Button>}
              <span className="wfe-spacer" />
              <Button size="compact" variant="primary" disabled={mine.length > 0}
                onClick={() => onTestStage(stage.id)}>{t("workflows.ed.step.test")}</Button>
            </div>
          </>
        )}
      </Tabs>
      </DataMapContext.Provider>
    </Drawer>
  );
}
