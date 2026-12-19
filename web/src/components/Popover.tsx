// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { type ReactNode, type RefObject, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useT } from "../i18n";

interface PopoverProps {
  open: boolean;
  anchor: RefObject<HTMLElement | null>;
  onClose: () => void;
  children: ReactNode;
  width?: number;
  label?: string;
}

/** Caixa flutuante ancorada num elemento (portal + posição fixa: não é cortada por containers com scroll). */
export function Popover({ open, anchor, onClose, children, width, label }: PopoverProps) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number; minWidth: number; maxH: number } | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useLayoutEffect(() => {
    if (!open || !anchor.current) return;
    const place = () => {
      const r = anchor.current!.getBoundingClientRect();
      const below = window.innerHeight - r.bottom - 12;
      const above = r.top - 12;
      const flip = below < 220 && above > below;
      const maxH = Math.max(160, Math.min(360, flip ? above : below));
      const w = width ?? r.width;
      setPos({
        left: Math.max(8, Math.min(r.left, window.innerWidth - w - 8)),
        top: flip ? Math.max(8, r.top - maxH - 4) : r.bottom + 4,
        minWidth: r.width,
        maxH,
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open, anchor, width]);

  useEffect(() => {
    if (!open) return;
    const down = (e: MouseEvent) => {
      const n = e.target as Node;
      if (!ref.current?.contains(n) && !anchor.current?.contains(n)) onCloseRef.current();
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); onCloseRef.current(); anchor.current?.focus(); } };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key, true);
    return () => { document.removeEventListener("mousedown", down); document.removeEventListener("keydown", key, true); };
  }, [open, anchor]);

  if (!open || !pos) return null;
  return createPortal(
    <div ref={ref} className="popover" role="dialog" aria-label={label} style={{ left: pos.left, top: pos.top, minWidth: pos.minWidth, width, maxHeight: pos.maxH }}>
      {children}
    </div>,
    document.body,
  );
}

export interface ComboOption { value: string; label: string; group?: string; hint?: string; disabled?: boolean }

interface ComboboxProps {
  value: string;
  options: ComboOption[];
  onChange: (value: string) => void;
  placeholder?: string;
  /** Permite digitar um valor que não está na lista (ex.: caminho, id). */
  allowCustom?: boolean;
  disabled?: boolean;
  "aria-label"?: string;
}

/** Seleção com busca, agrupamento e teclado (↑↓ Enter Esc). Substitui o <select> nativo. */
export function Combobox({ value, options, onChange, placeholder, allowCustom = false, disabled, ...rest }: ComboboxProps) {
  const { t } = useT();
  const btn = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const current = options.find((o) => o.value === value);

  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return options.filter((o) => !s || o.label.toLowerCase().includes(s) || o.value.toLowerCase().includes(s) || (o.hint ?? "").toLowerCase().includes(s));
  }, [options, q]);
  const custom = allowCustom && q.trim() && !options.some((o) => o.value === q.trim()) ? q.trim() : null;
  const total = shown.length + (custom ? 1 : 0);

  const pick = (v: string) => { onChange(v); setOpen(false); setQ(""); btn.current?.focus(); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(i + 1, total - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      if (idx < shown.length) { const o = shown[idx]; if (o && !o.disabled) pick(o.value); } else if (custom) pick(custom);
    }
  };
  let lastGroup: string | undefined;

  return (
    <>
      <button
        ref={btn}
        type="button"
        className="input cbx-btn"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={rest["aria-label"]}
        onClick={() => { setOpen((o) => !o); setIdx(0); }}
      >
        <span className={current || value ? "" : "cbx-placeholder"}>{current?.label ?? (value || placeholder || t("workflows.ed.select"))}</span>
        <span aria-hidden className="cbx-caret">▾</span>
      </button>
      <Popover open={open} anchor={btn} onClose={() => setOpen(false)} label={rest["aria-label"]}>
        <input
          autoFocus
          className="input cbx-search"
          value={q}
          placeholder={t("workflows.ed.search")}
          onChange={(e) => { setQ(e.target.value); setIdx(0); }}
          onKeyDown={onKey}
          aria-label={t("workflows.ed.search")}
        />
        <ul className="cbx-list" role="listbox">
          {shown.map((o, i) => {
            const head = o.group && o.group !== lastGroup ? <li className="cbx-group" role="presentation" key={`g-${o.group}`}>{o.group}</li> : null;
            lastGroup = o.group;
            return (
              <span key={o.value} style={{ display: "contents" }}>
                {head}
                <li
                  role="option"
                  aria-selected={o.value === value}
                  aria-disabled={o.disabled || undefined}
                  className={`cbx-opt ${i === idx ? "active" : ""} ${o.disabled ? "disabled" : ""}`}
                  onMouseEnter={() => setIdx(i)}
                  onMouseDown={(e) => { e.preventDefault(); if (!o.disabled) pick(o.value); }}
                >
                  <span>{o.label}</span>
                  {o.hint && <small>{o.hint}</small>}
                </li>
              </span>
            );
          })}
          {custom && (
            <li role="option" aria-selected={false} className={`cbx-opt ${idx === shown.length ? "active" : ""}`} onMouseDown={(e) => { e.preventDefault(); pick(custom); }}>
              <span>{custom}</span>
            </li>
          )}
          {total === 0 && <li className="cbx-empty">{t("workflows.ed.noResults")}</li>}
        </ul>
      </Popover>
    </>
  );
}
