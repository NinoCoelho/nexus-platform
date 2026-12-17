import { useEffect, useMemo, useRef, useState } from "react";
import { useT } from "../../../i18n";
import { Popover } from "../../Popover";
import { type Variable, activeExpr, completeExpr, filterPaths, insertAt, isKnownPath } from "./variables";
import { clearActiveField, setActiveField, useDataMap } from "./dataMap";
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
        {variables.length === 0 && <p className="cbx-empty">{t("workflows.ed.varNone")}</p>}
        {groups.map(([title, list]) => list.length > 0 && (
          <div key={title}>
            <div className="cbx-group">{title}</div>
            <ul className="cbx-list">
              {list.map((v) => (
                <li key={v.token} role="button" tabIndex={0} className="cbx-opt"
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

const EXPR_RE = /\$\{([^}]*)\}/g;

/** Backdrop mirroring the text: `${...}` painted as chips, red when the path is unknown among the sources. */
function Highlight({ value, check }: { value: string; check: (expr: string) => boolean | null }) {
  const parts: React.ReactNode[] = [];
  let last = 0, n = 0;
  for (const m of value.matchAll(EXPR_RE)) {
    const at = m.index ?? 0;
    if (at > last) parts.push(value.slice(last, at));
    const ok = check(m[1]);
    parts.push(<mark key={n++} className={`vf-chip ${ok === false ? "bad" : ""}`}>{m[0]}</mark>);
    last = at + m[0].length;
  }
  parts.push(value.slice(last) + (value.endsWith("\n") ? " " : ""));
  return <>{parts}</>;
}

/** Input/textarea with variable mapping: `{ }` picker, `${` autocomplete, chips, click-to-insert from the data panel
 *  and drops of dragged data nodes (the browser places text/plain drops at the pointer's caret). */
export function VarField({ value, onChange, variables, multiline, placeholder, id, ...rest }: FieldProps) {
  const { t } = useT();
  const el = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLDivElement>(null);
  const owner = useRef({}).current;
  const map = useDataMap();
  const [caret, setCaret] = useState(0);
  const [focused, setFocused] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [sel, setSel] = useState(0);
  const [scroll, setScroll] = useState({ left: 0, top: 0 });
  const valueRef = useRef(value);
  valueRef.current = value;
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  const insert = (token: string) => {
    const n = el.current;
    const v = valueRef.current;
    const r = insertAt(v, token, n?.selectionStart ?? v.length, n?.selectionEnd ?? v.length);
    onChangeRef.current(r.value);
    requestAnimationFrame(() => { n?.focus(); n?.setSelectionRange(r.caret, r.caret); });
  };
  const pick = insert;
  useEffect(() => () => clearActiveField(owner), [owner]);

  const paths = useMemo(() => map?.paths ?? (variables ?? []).map((v) => v.token.replace(/^\$\{|\}$/g, "")), [map, variables]);
  const act = focused && !dismissed ? activeExpr(value, caret) : null;
  const options = useMemo(() => (act ? filterPaths(paths, act.query) : []), [act?.query, paths]); // eslint-disable-line react-hooks/exhaustive-deps
  const open = !!act && options.length > 0;
  const cur = Math.min(sel, Math.max(0, options.length - 1));
  const accept = (path: string) => {
    const r = completeExpr(value, caret, path);
    if (!r) return;
    onChange(r.value);
    setDismissed(false);
    requestAnimationFrame(() => { el.current?.focus(); el.current?.setSelectionRange(r.caret, r.caret); setCaret(r.caret); });
  };
  const sync = () => {
    const n = el.current;
    if (!n) return;
    setCaret(n.selectionStart ?? 0);
    setScroll({ left: n.scrollLeft, top: n.scrollTop });
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!open) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setSel((cur + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length); }
    else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); accept(options[cur]); }
    else if (e.key === "Escape") { e.stopPropagation(); setDismissed(true); }
  };
  const hasChips = value.includes("${");
  const check = (expr: string) => (map ? isKnownPath(expr, map.index) : null);
  const common = {
    ref: el, id, value, placeholder, "aria-label": rest["aria-label"],
    className: `input ${multiline ? "textarea" : ""} ${hasChips ? "vf-on" : ""}`,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => { onChange(e.target.value); setDismissed(false); setSel(0); requestAnimationFrame(sync); },
    onFocus: () => { setFocused(true); setActiveField(owner, insert); sync(); },
    onBlur: () => setFocused(false),
    onSelect: sync, onKeyUp: sync, onClick: sync, onScroll: sync, onKeyDown,
    onDrop: () => { setActiveField(owner, insert); }, // the browser itself inserts the dropped text/plain at the pointer
  };
  return (
    <div className={`var-field ${multiline ? "multi" : ""}`}>
      <div ref={wrap} className="vf-wrap">
        {hasChips && (
          <div ref={back} className={`vf-back ${multiline ? "multi" : ""}`} aria-hidden="true">
            <div className="vf-text" style={{ transform: `translate(${-scroll.left}px, ${-scroll.top}px)` }}><Highlight value={value} check={check} /></div>
          </div>
        )}
        {multiline ? <textarea rows={3} {...common} /> : <input {...common} />}
      </div>
      <Popover open={open} anchor={wrap} onClose={() => setDismissed(true)} width={320} label={t("workflows.ed.insertVar")}>
        <ul className="cbx-list" role="listbox">
          {options.map((p, i) => (
            <li key={p} role="option" aria-selected={i === cur} className={`cbx-opt ${i === cur ? "active" : ""}`}
              onMouseDown={(e) => { e.preventDefault(); accept(p); }} onMouseEnter={() => setSel(i)}>
              <span className="mono">{p}</span>
            </li>
          ))}
        </ul>
      </Popover>
      {variables && <VariablePicker variables={variables} onPick={pick} />}
    </div>
  );
}
