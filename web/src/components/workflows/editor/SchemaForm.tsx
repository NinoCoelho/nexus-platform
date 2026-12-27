// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { type ReactNode, useEffect, useId, useState } from "react";
import { useT } from "../../../i18n";
import { Combobox } from "../../Popover";
import { VarField } from "./VariablePicker";
import { type JsonSchema, coerceNumber, kindOf, labelOf, prune } from "./schema";
import type { Variable } from "./variables";
import "../../../styles/editor.css";

export type WidgetProps = { schema: JsonSchema; value: unknown; onChange: (v: unknown) => void; label: string };
export type Widgets = Record<string, (p: WidgetProps) => ReactNode>;

interface Props {
  schema: JsonSchema;
  value: Record<string, unknown> | undefined;
  onChange: (v: Record<string, unknown>) => void;
  variables?: Variable[];
  /** Widgets por `x-widget` (board, lane, cron…). Sem widget registrado, cai num campo de texto. */
  widgets?: Widgets;
}

/** Form generated from JSON Schema. What does not fit a form (oneOf, free objects) becomes a JSON field. */
export function SchemaForm({ schema, value, onChange, variables, widgets }: Props) {
  const v = value ?? {};
  const set = (key: string, next: unknown) => onChange(prune({ ...v, [key]: next }, schema) as Record<string, unknown>);
  const req = new Set(schema.required ?? []);
  return (
    <div className="sform">
      {Object.entries(schema.properties ?? {}).map(([key, s]) => (
        <Field key={key} name={key} schema={s} required={req.has(key)} value={v[key]} onChange={(n) => set(key, n)} variables={variables} widgets={widgets} />
      ))}
    </div>
  );
}

interface FieldProps {
  name: string; schema: JsonSchema; required: boolean; value: unknown;
  onChange: (v: unknown) => void; variables?: Variable[]; widgets?: Widgets;
}

function Field({ name, schema, required, value, onChange, variables, widgets }: FieldProps) {
  const { t } = useT();
  const id = useId();
  const label = labelOf(name, schema);
  const kind = kindOf(schema);
  let control: ReactNode;
  switch (kind) {
    case "boolean":
      control = <input id={id} type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked || undefined)} />;
      break;
    case "enum":
      control = (
        <Combobox aria-label={label} value={value === undefined ? "" : String(value)}
          options={[ // an optional choice can be cleared again
            ...(!required && value !== undefined ? [{ value: "", label: "—" }] : []),
            ...(schema.enum ?? []).map((o) => ({ value: String(o), label: String(o) }))]}
          onChange={(x) => onChange(x === "" ? undefined : (schema.enum ?? []).find((o) => String(o) === x) ?? x)} />
      );
      break;
    case "number":
      control = (
        <VarField id={id} value={value === undefined ? "" : String(value)} variables={variables}
          onChange={(s) => onChange(coerceNumber(s, schema.type === "integer"))} />
      );
      break;
    case "list":
      control = <ListField value={Array.isArray(value) ? (value as unknown[]).map(String) : []} onChange={onChange} variables={variables} label={label} />;
      break;
    case "object":
      control = <SchemaForm schema={schema} value={(value as Record<string, unknown>) ?? {}} variables={variables} widgets={widgets}
        onChange={(o) => onChange(Object.keys(o).length ? o : undefined)} />;
      break;
    case "json":
      control = <JsonField id={id} value={value} onChange={onChange} />;
      break;
    case "widget": {
      const W = widgets?.[String(schema["x-widget"])];
      control = W ? W({ schema, value, onChange, label })
        : <VarField id={id} value={value === undefined ? "" : String(value)} variables={variables} onChange={(s) => onChange(s || undefined)} />;
      break;
    }
    default:
      control = <VarField id={id} multiline={kind === "textarea"} value={value === undefined ? "" : String(value)}
        variables={variables} onChange={(s) => onChange(s === "" ? undefined : s)} />;
  }
  return (
    <div className="field">
      <label htmlFor={id}>
        {label}
        {required && <span className="req" title={t("workflows.ed.required")}> *</span>}
      </label>
      {control}
      {schema.description && <span className="help">{schema.description}</span>}
    </div>
  );
}

function ListField({ value, onChange, variables, label }: { value: string[]; onChange: (v: unknown) => void; variables?: Variable[]; label: string }) {
  const { t } = useT();
  const set = (next: string[]) => onChange(next.length ? next : undefined);
  return (
    <div className="list-field">
      {value.map((item, i) => (
        <div className="list-row" key={i}>
          <VarField aria-label={`${label} ${i + 1}`} value={item} variables={variables} onChange={(s) => set(value.map((x, j) => (j === i ? s : x)))} />
          <button type="button" className="icon-btn" aria-label={t("workflows.ed.removeItem")} onClick={() => set(value.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <button type="button" className="link-btn" onClick={() => onChange([...value, ""])}>+ {t("workflows.ed.addItem")}</button>
    </div>
  );
}

function JsonField({ id, value, onChange }: { id: string; value: unknown; onChange: (v: unknown) => void }) {
  const { t } = useT();
  const text = value === undefined ? "" : JSON.stringify(value, null, 2);
  const [draft, setDraft] = useState(text);
  const [bad, setBad] = useState(false);
  useEffect(() => { // external change (undo, other tab): resync unless the user is mid-edit on invalid text
    if (!bad) setDraft(text);
  }, [text, bad]);
  return (
    <>
      <textarea id={id} className={`input textarea mono ${bad ? "invalid" : ""}`} rows={4} spellCheck={false} value={draft}
        aria-invalid={bad || undefined} aria-label={t("workflows.ed.jsonHint")}
        onChange={(e) => {
          const s = e.target.value;
          setDraft(s);
          if (s.trim() === "") { setBad(false); onChange(undefined); return; }
          try { onChange(JSON.parse(s)); setBad(false); } catch { setBad(true); }
        }} />
      {bad && <span className="error-text">{t("workflows.ed.jsonInvalid")}</span>}
    </>
  );
}
