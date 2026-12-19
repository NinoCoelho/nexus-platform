// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useT } from "../../../i18n";
import { Popover } from "../../Popover";
import { type Variable, activeExpr, completeExpr, filterPaths, insertAt, isKnownPath } from "./variables";
import { clearActiveField, setActiveField, useDataMap } from "./dataMap";
import "../../../styles/editor.css";

interface PickerProps { variables: Variable[]; onPick: (token: string) => void; disabled?: boolean }

/** `{ }` button that lists the available variables (trigger and previous steps) and returns `${...}`. */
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
  /** Autocomplete only while the user is typing an expression: armed by input, disarmed by clicks, blur, Esc. */
  const [armed, setArmed] = useState(false);
  const [sel, setSel] = useState(0);
  const valueRef = useRef(value);
  valueRef.current = value;
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  const insert = (token: string) => {
    const n = el.current;
    const v = valueRef.current;
    // A field the user never focused has its caret at 0: append instead of prepending.
    const at = n && touched.current ? n.selectionStart ?? v.length : v.length;
    const end = n && touched.current ? n.selectionEnd ?? at : at;
    const r = insertAt(v, token, at, end);
    onChangeRef.current(r.value);
    touched.current = true;
    requestAnimationFrame(() => { n?.focus(); n?.setSelectionRange(r.caret, r.caret); });
  };
  const touched = useRef(false);
  useEffect(() => () => clearActiveField(owner), [owner]);

  const paths = useMemo(() => map?.paths ?? (variables ?? []).map((v) => v.token.replace(/^\$\{|\}$/g, "")), [map, variables]);
  const act = armed ? activeExpr(value, caret) : null;
  const options = useMemo(() => (act ? filterPaths(paths, act.query) : []), [act?.query, paths]); // eslint-disable-line react-hooks/exhaustive-deps
  const open = options.length > 0;
  const cur = Math.min(sel, Math.max(0, options.length - 1));
  const accept = (path: string) => {
    const r = completeExpr(value, caret, path);
    setArmed(false);
    if (!r) return;
    onChange(r.value);
    requestAnimationFrame(() => { el.current?.focus(); el.current?.setSelectionRange(r.caret, r.caret); setCaret(r.caret); });
  };

  const hasChips = value.includes("${");
  /** The backdrop must lay text out exactly like the field: copy the metrics that affect wrapping and position. */
  const mirror = () => {
    const n = el.current, b = back.current;
    if (!n || !b) return;
    const cs = getComputedStyle(n);
    for (const k of ["fontFamily", "fontSize", "fontWeight", "fontStyle", "letterSpacing", "lineHeight", "textIndent", "tabSize",
      "paddingTop", "paddingRight", "paddingBottom", "paddingLeft", "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth", "boxSizing"] as const) {
      b.style[k] = cs[k];
    }
    // The field's own scrollbar narrows its text box; keep the backdrop's wrapping width identical.
    b.style.width = `${n.clientWidth + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth)}px`;
    b.style.height = `${n.offsetHeight}px`;
    b.scrollTop = n.scrollTop;
    b.scrollLeft = n.scrollLeft;
  };
  useLayoutEffect(mirror);
  useEffect(() => {
    const n = el.current;
    if (!n || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => mirror());
    ro.observe(n);
    return () => ro.disconnect();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const caretNow = () => setCaret(el.current?.selectionStart ?? 0);
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!open) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); setSel((cur + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length); }
    else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); accept(options[cur]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setArmed(false); }
  };
  const check = (expr: string) => (map ? isKnownPath(expr, map.index) : null);
  const common = {
    ref: el, id, value, placeholder, "aria-label": rest["aria-label"],
    "aria-autocomplete": "list" as const, "aria-expanded": open,
    className: `input ${multiline ? "textarea" : ""} ${hasChips ? "vf-on" : ""}`,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      onChange(e.target.value); setCaret(e.target.selectionStart ?? 0); setArmed(true); setSel(0);
    },
    onFocus: () => { touched.current = true; setActiveField(owner, insert); },
    onBlur: () => setArmed(false),
    onMouseDown: () => setArmed(false),
    onKeyUp: (e: React.KeyboardEvent) => { if (!open || !["ArrowDown", "ArrowUp", "Enter", "Tab"].includes(e.key)) caretNow(); },
    onSelect: caretNow,
    onScroll: mirror,
    onKeyDown,
    onDrop: () => { setActiveField(owner, insert); }, // the browser itself inserts the dropped text/plain at the pointer
  };
  return (
    <div className={`var-field ${multiline ? "multi" : ""}`}>
      <div ref={wrap} className="vf-wrap">
        {hasChips && (
          <div ref={back} className={`vf-back ${multiline ? "multi" : ""}`} aria-hidden="true"><Highlight value={value} check={check} /></div>
        )}
        {multiline ? <textarea rows={3} {...common} /> : <input {...common} />}
      </div>
      <Popover open={open} anchor={wrap} onClose={() => setArmed(false)} width={320} label={t("workflows.ed.insertVar")}>
        <ul className="cbx-list" role="listbox">
          {options.map((p, i) => (
            <li key={p} role="option" aria-selected={i === cur} className={`cbx-opt ${i === cur ? "active" : ""}`}
              onMouseDown={(e) => { e.preventDefault(); accept(p); }} onMouseEnter={() => setSel(i)}>
              <span className="mono">{p}</span>
            </li>
          ))}
        </ul>
      </Popover>
      {variables && <VariablePicker variables={variables} onPick={insert} />}
    </div>
  );
}
