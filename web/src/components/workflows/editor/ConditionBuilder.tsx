// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { useT } from "../../../i18n";
import { Combobox } from "../../Popover";
import { type Condition, NO_VALUE, OPS, type Op, type Row, fromExpression, toExpression } from "./condition";
import { VarField } from "./VariablePicker";
import type { Variable } from "./variables";
import "../../../styles/editor.css";

interface Props { value: string | undefined; onChange: (expr: string | undefined) => void; variables: Variable[] }

const strip = (token: string) => token.replace(/^\$\{|\}$/g, "");

/** Condição de execução (`run_if`) montada em linhas. Expressões fora do subconjunto geram o campo avançado. */
export function ConditionBuilder({ value, onChange, variables }: Props) {
  const { t } = useT();
  const parsed = useMemo(() => fromExpression(value), [value]);
  const [cond, setCond] = useState<Condition>(parsed ?? { join: "and", rows: [] });
  const [advanced, setAdvanced] = useState(parsed === null);

  useEffect(() => { // external change (undo, selecting another step)
    if (parsed === null) { setAdvanced(true); return; }
    if (toExpression(cond) !== (value ?? "").trim()) { setCond(parsed); setAdvanced(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  const commit = (next: Condition) => { setCond(next); onChange(toExpression(next) || undefined); };
  const setRow = (i: number, patch: Partial<Row>) => commit({ ...cond, rows: cond.rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  const paths = variables.map((v) => ({ value: strip(v.token), label: v.label, group: v.group === "trigger" ? t("workflows.ed.varTrigger") : t("workflows.ed.varSteps") }));

  if (advanced) {
    return (
      <div className="cond">
        {parsed === null && <p className="help">{t("workflows.ed.cond.advancedHint")}</p>}
        <label className="sr-only" htmlFor="cond-adv">{t("workflows.ed.cond.advanced")}</label>
        <VarField id="cond-adv" value={value ?? ""} onChange={(s) => onChange(s.trim() ? s : undefined)} multiline />
        <button type="button" className="link-btn" onClick={() => { setCond({ join: "and", rows: [] }); onChange(undefined); setAdvanced(false); }}>
          {t("workflows.ed.cond.useBuilder")}
        </button>
      </div>
    );
  }
  return (
    <div className="cond">
      {cond.rows.length === 0 && <p className="help">{t("workflows.ed.cond.none")}</p>}
      {cond.rows.length > 1 && (
        <div className="seg" role="group">
          {(["and", "or"] as const).map((j) => (
            <button key={j} type="button" aria-pressed={cond.join === j} className={cond.join === j ? "active" : ""} onClick={() => commit({ ...cond, join: j })}>
              {t(j === "and" ? "workflows.ed.cond.all" : "workflows.ed.cond.any")}
            </button>
          ))}
        </div>
      )}
      {cond.rows.map((r, i) => (
        <div className="cond-row" key={i}>
          <Combobox aria-label={t("workflows.ed.cond.path")} value={r.path} options={paths} allowCustom onChange={(p) => setRow(i, { path: p })} />
          <Combobox aria-label="op" value={r.op} options={OPS.map((o) => ({ value: o, label: t(`workflows.ed.cond.op.${o}` as never) }))} onChange={(o) => setRow(i, { op: o as Op })} />
          {!NO_VALUE.includes(r.op) && (
            <input className="input" aria-label={t("workflows.ed.cond.value")} placeholder={t("workflows.ed.cond.value")} value={r.value} onChange={(e) => setRow(i, { value: e.target.value })} />
          )}
          <button type="button" className="icon-btn" aria-label={t("workflows.ed.cond.removeRow")} onClick={() => commit({ ...cond, rows: cond.rows.filter((_, j) => j !== i) })}>×</button>
        </div>
      ))}
      <div className="cond-actions">
        <button type="button" className="link-btn" onClick={() => commit({ ...cond, rows: [...cond.rows, { path: paths[paths.length - 1]?.value ?? "", op: "eq", value: "" }] })}>
          + {t("workflows.ed.cond.addRow")}
        </button>
        <button type="button" className="link-btn" onClick={() => setAdvanced(true)}>{t("workflows.ed.cond.useAdvanced")}</button>
      </div>
    </div>
  );
}
