import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Button } from "../Button";
import { Input, Textarea } from "../Input";
import { useT } from "../../i18n";
import type { RunStatus } from "./api";
import {
  FIELDS, ID_RE, NODE_H, NODE_W, STAGE_TYPES, addStage, layout, removeStage, renameStage,
  setRetry, setStageField, setStageType, stagesOf, toggleDep, wouldCycle,
  type FieldSpec, type StageDoc, type WfDoc,
} from "./canvasModel";

interface Props {
  doc: WfDoc | null;
  parseErrors: string[];
  problems: string[];
  run: RunStatus | null;
  onChange: (doc: WfDoc) => void;
}

/** Canvas editável: o YAML continua sendo a fonte da verdade; aqui se edita o documento dele. */
export default function WorkflowCanvas({ doc, parseErrors, problems, run, onChange }: Props) {
  const { t } = useT();
  const [selected, setSelected] = useState<string | null>(null);
  const [linking, setLinking] = useState(false);
  const [newType, setNewType] = useState<string>("tool");
  const [msg, setMsg] = useState("");

  const stages = useMemo(() => stagesOf(doc), [doc]);
  const lay = useMemo(() => layout(stages), [stages]);
  useEffect(() => {
    if (selected && !stages.some((s) => s.id === selected)) { setSelected(null); setLinking(false); }
  }, [stages, selected]);

  if (!doc) {
    return (
      <div className="wfc">
        <p className="wf-note">{t("workflows.canvas.unparsable")}</p>
        {parseErrors.length > 0 && <ul className="wf-errors">{parseErrors.map((m, i) => <li key={i}>{m}</li>)}</ul>}
      </div>
    );
  }

  const commit = (d: WfDoc | null, failure?: string) => {
    if (!d) { setMsg(failure ?? ""); return; }
    setMsg("");
    onChange(d);
  };
  const sel = stages.find((s) => s.id === selected) ?? null;

  const add = () => {
    const r = addStage(doc, newType, selected ?? undefined);
    setSelected(r.id);
    commit(r.doc);
  };
  const onNode = (id: string) => {
    if (linking && selected && id !== selected) {
      commit(toggleDep(doc, selected, id), t("workflows.canvas.cycle"));
      return;
    }
    setSelected(id);
  };
  const edges = stages.flatMap((s) =>
    (s.run_after ?? []).filter((d) => lay.pos[d] && lay.pos[s.id]).map((d) => ({ from: d, to: s.id })));

  return (
    <div className="wfc">
      <div className="wfc-toolbar">
        <select className="wf-select" aria-label={t("workflows.canvas.addType")} value={newType} onChange={(e) => setNewType(e.target.value)}>
          {STAGE_TYPES.map((ty) => <option key={ty} value={ty}>{ty}</option>)}
        </select>
        <Button size="compact" variant="primary" onClick={add}>{t("workflows.canvas.add")}</Button>
        {sel && (
          <>
            <Button size="compact" aria-pressed={linking} onClick={() => setLinking((v) => !v)}>
              {linking ? t("workflows.canvas.cancelConnect") : t("workflows.canvas.connect")}
            </Button>
            <Button size="compact" variant="destructive" onClick={() => { commit(removeStage(doc, sel.id)); setSelected(null); setLinking(false); }}>
              {t("workflows.canvas.delete")}
            </Button>
          </>
        )}
      </div>
      {linking && sel && <p className="wf-note wfc-hint">{t("workflows.canvas.connecting", { id: sel.id })}</p>}
      {msg && <p className="wf-banner err" role="alert">{msg}</p>}
      {Array.isArray(doc.triggers) && doc.triggers.length > 0 && (
        <p className="wfc-triggers" title={t("workflows.canvas.triggers")}>
          {doc.triggers.map((tr, i) => <span key={i} className="wf-badge">{tr.type}</span>)}
        </p>
      )}
      <div className="wfc-scroll">
        {stages.length === 0 ? <p className="wf-note">{t("workflows.canvas.empty")}</p> : (
          <svg className="wfc-svg" width={lay.width} height={lay.height} role="group" aria-label={t("workflows.canvas.title")}>
            <defs>
              <marker id="wfc-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0 0 L8 4 L0 8 z" className="wfc-arrow" />
              </marker>
            </defs>
            {edges.map((e) => {
              const a = lay.pos[e.from], b = lay.pos[e.to];
              const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2, x2 = b.x, y2 = b.y + NODE_H / 2;
              const on = selected === e.from || selected === e.to;
              return <path key={`${e.from}>${e.to}`} className={`wfc-edge ${on ? "on" : ""}`} d={`M${x1} ${y1} C${x1 + 40} ${y1} ${x2 - 40} ${y2} ${x2} ${y2}`} markerEnd="url(#wfc-arrow)" />;
            })}
            {stages.map((s) => {
              const p = lay.pos[s.id];
              const st = run?.stages[s.id]?.status;
              return (
                <g key={s.id} role="button" tabIndex={0} aria-pressed={selected === s.id} aria-label={`${s.id} (${s.type})`}
                  className={`wfc-node ${selected === s.id ? "sel" : ""} ${st ? `st-${st}` : ""}`}
                  transform={`translate(${p.x} ${p.y})`}
                  onClick={() => onNode(s.id)}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onNode(s.id); } }}>
                  <rect width={NODE_W} height={NODE_H} rx={8} />
                  <text x={12} y={24} className="wfc-id">{s.id.length > 20 ? `${s.id.slice(0, 19)}…` : s.id}</text>
                  <text x={12} y={42} className="wfc-type">{s.type}{s.run_if ? " · if" : ""}{Array.isArray(s.choose) ? " · route" : ""}</text>
                </g>
              );
            })}
          </svg>
        )}
      </div>
      {problems.length > 0 && (
        <details className="wfc-problems">
          <summary>{t("workflows.canvas.problems")} ({problems.length})</summary>
          <ul className="wf-errors">{problems.map((m, i) => <li key={i}>{m}</li>)}</ul>
        </details>
      )}
      {sel
        ? <Inspector key={sel.id} doc={doc} stage={sel} stages={stages} commit={commit} onRenamed={setSelected} />
        : <p className="wf-note">{t("workflows.canvas.select")}</p>}
      <p className="wf-note wfc-regen">{t("workflows.canvas.regenNote")}</p>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="wfc-field"><span className="wfc-label">{label}</span>{children}</label>;
}

function Inspector({ doc, stage, stages, commit, onRenamed }: {
  doc: WfDoc; stage: StageDoc; stages: StageDoc[];
  commit: (d: WfDoc | null, failure?: string) => void; onRenamed: (id: string) => void;
}) {
  const { t } = useT();
  const [idDraft, setIdDraft] = useState(stage.id);
  const setField = (key: string, value: unknown) => commit(setStageField(doc, stage.id, key, value));
  const others = stages.filter((s) => s.id !== stage.id);

  const rename = () => {
    const v = idDraft.trim();
    if (v === stage.id) return;
    const next = ID_RE.test(v) ? renameStage(doc, stage.id, v) : null;
    if (next) { onRenamed(v); commit(next); } else { setIdDraft(stage.id); commit(null, t("workflows.canvas.idTaken")); }
  };

  return (
    <div className="wfc-inspector">
      <Field label={t("workflows.field.id")}>
        <Input value={idDraft} onChange={(e) => setIdDraft(e.target.value)} onBlur={rename}
          onKeyDown={(e) => { if (e.key === "Enter") rename(); }} />
      </Field>
      <Field label={t("workflows.field.type")}>
        <select className="wf-select" value={stage.type} onChange={(e) => commit(setStageType(doc, stage.id, e.target.value))}>
          {STAGE_TYPES.map((ty) => <option key={ty} value={ty}>{ty}</option>)}
        </select>
      </Field>
      <fieldset className="wfc-deps">
        <legend className="wfc-label">{t("workflows.field.dependsOn")}</legend>
        {others.length === 0 && <span className="wf-note">{t("workflows.field.none")}</span>}
        {others.map((o) => {
          const on = stage.run_after?.includes(o.id) ?? false;
          const blocked = !on && wouldCycle(stages, o.id, stage.id);
          return (
            <label key={o.id} className="wfc-dep" title={blocked ? t("workflows.canvas.cycle") : undefined}>
              <input type="checkbox" checked={on} disabled={blocked} onChange={() => commit(toggleDep(doc, o.id, stage.id), t("workflows.canvas.cycle"))} />
              {o.id}
            </label>
          );
        })}
      </fieldset>
      {(FIELDS[stage.type] ?? []).map((f) => <TypeField key={`${stage.id}:${f.key}`} spec={f} stage={stage} onSet={setField} />)}
      <Field label={t("workflows.field.runIf")}>
        <Input defaultValue={stage.run_if ?? ""} key={`runif:${stage.run_if ?? ""}`} onBlur={(e) => { if (e.target.value !== (stage.run_if ?? "")) setField("run_if", e.target.value.trim()); }} />
      </Field>
      <div className="wfc-row">
        <Field label={t("workflows.field.attempts")}>
          <Input type="number" min={1} max={10} defaultValue={stage.retry?.max_attempts ?? 1}
            onBlur={(e) => commit(setRetry(doc, stage.id, Number(e.target.value) || undefined, stage.retry?.backoff_s))} />
        </Field>
        <Field label={t("workflows.field.backoff")}>
          <Input type="number" min={0} defaultValue={stage.retry?.backoff_s ?? 0}
            onBlur={(e) => commit(setRetry(doc, stage.id, stage.retry?.max_attempts, Number(e.target.value) || undefined))} />
        </Field>
      </div>
    </div>
  );
}

function TypeField({ spec, stage, onSet }: { spec: FieldSpec; stage: StageDoc; onSet: (k: string, v: unknown) => void }) {
  const { t } = useT();
  const raw = stage[spec.key];
  const [jsonErr, setJsonErr] = useState(false);
  const label = t(`workflows.field.${spec.key}` as never);
  const text = typeof raw === "string" ? raw : "";
  const changed = (v: string) => v !== text;

  switch (spec.kind) {
    case "textarea":
      return (
        <Field label={label}>
          <Textarea rows={4} defaultValue={text} onBlur={(e) => { if (changed(e.target.value)) onSet(spec.key, e.target.value); }} />
        </Field>
      );
    case "json":
      return (
        <Field label={label}>
          <Textarea rows={4} spellCheck={false} aria-invalid={jsonErr} defaultValue={raw === undefined ? "" : JSON.stringify(raw, null, 2)}
            onBlur={(e) => {
              const v = e.target.value.trim();
              if (!v) { setJsonErr(false); onSet(spec.key, undefined); return; }
              try { setJsonErr(false); onSet(spec.key, JSON.parse(v)); } catch { setJsonErr(true); }
            }} />
          {jsonErr && <span className="wf-banner err" role="alert">{t("workflows.canvas.jsonInvalid")}</span>}
        </Field>
      );
    case "list":
      return (
        <Field label={label}>
          <Input defaultValue={Array.isArray(raw) ? raw.join(", ") : ""}
            onBlur={(e) => onSet(spec.key, e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} />
        </Field>
      );
    case "number":
      return (
        <Field label={label}>
          <Input type="number" min={0} defaultValue={typeof raw === "number" ? raw : ""}
            onBlur={(e) => onSet(spec.key, e.target.value === "" ? undefined : Number(e.target.value))} />
        </Field>
      );
    default:
      return (
        <Field label={label}>
          <Input defaultValue={text} onBlur={(e) => { if (changed(e.target.value)) onSet(spec.key, e.target.value.trim()); }} />
        </Field>
      );
  }
}
