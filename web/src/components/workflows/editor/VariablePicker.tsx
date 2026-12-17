import { useRef, useState } from "react";
import { useT } from "../../../i18n";
import { Popover } from "../../Popover";
import { type Variable, insertAt } from "./variables";
import "../../../styles/editor.css";

interface PickerProps { variables: Variable[]; onPick: (token: string) => void; disabled?: boolean }

/** Botão `{ }` que lista as variáveis disponíveis (gatilho e etapas anteriores) e devolve `${...}`. */
export function VariablePicker({ variables, onPick, disabled }: PickerProps) {
  const { t } = useT();
  const btn = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const groups: [string, Variable[]][] = [
    [t("workflows.ed.varTrigger"), variables.filter((v) => v.group === "trigger")],
    [t("workflows.ed.varSteps"), variables.filter((v) => v.group === "step")],
  ];
  return (
    <>
      <button ref={btn} type="button" className="var-btn" disabled={disabled} aria-haspopup="dialog" aria-expanded={open}
        title={t("workflows.ed.insertVar")} aria-label={t("workflows.ed.insertVar")} onClick={() => setOpen((o) => !o)}>{"{ }"}</button>
      <Popover open={open} anchor={btn} onClose={() => setOpen(false)} width={300} label={t("workflows.ed.insertVar")}>
        {variables.length === 0 && <p className="combo-empty">{t("workflows.ed.varNone")}</p>}
        {groups.map(([title, list]) => list.length > 0 && (
          <div key={title}>
            <div className="combo-group">{title}</div>
            <ul className="combo-list">
              {list.map((v) => (
                <li key={v.token} role="button" tabIndex={0} className="combo-opt"
                  onMouseDown={(e) => { e.preventDefault(); onPick(v.token); setOpen(false); }}
                  onKeyDown={(e) => { if (e.key === "Enter") { onPick(v.token); setOpen(false); } }}>
                  <span className="mono">{v.label}</span>{v.hint && <small>{v.hint}</small>}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </Popover>
    </>
  );
}

interface FieldProps {
  value: string;
  onChange: (v: string) => void;
  variables?: Variable[];
  multiline?: boolean;
  placeholder?: string;
  id?: string;
  "aria-label"?: string;
}

/** Input/textarea com o seletor de variáveis: insere `${...}` na posição do cursor. */
export function VarField({ value, onChange, variables, multiline, placeholder, id, ...rest }: FieldProps) {
  const el = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const pick = (token: string) => {
    const n = el.current;
    const r = insertAt(value, token, n?.selectionStart ?? value.length, n?.selectionEnd ?? value.length);
    onChange(r.value);
    requestAnimationFrame(() => { n?.focus(); n?.setSelectionRange(r.caret, r.caret); });
  };
  const common = { ref: el, id, value, placeholder, "aria-label": rest["aria-label"], onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => onChange(e.target.value) };
  return (
    <div className={`var-field ${multiline ? "multi" : ""}`}>
      {multiline ? <textarea className="input textarea" rows={3} {...common} /> : <input className="input" {...common} />}
      {variables && <VariablePicker variables={variables} onPick={pick} />}
    </div>
  );
}
