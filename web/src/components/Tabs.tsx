// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { type KeyboardEvent, type ReactNode, useId, useRef } from "react";

export interface TabDef { id: string; label: ReactNode; badge?: ReactNode }

interface TabsProps {
  tabs: TabDef[];
  active: string;
  onChange: (id: string) => void;
  children: ReactNode; // content of the active panel
  label?: string;
}

/** Accessible tabs (WAI-ARIA tabs): arrows/Home/End move focus and activate. */
export function Tabs({ tabs, active, onChange, children, label }: TabsProps) {
  const base = useId();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const onKey = (e: KeyboardEvent) => {
    const i = tabs.findIndex((x) => x.id === active);
    let n = -1;
    if (e.key === "ArrowRight") n = (i + 1) % tabs.length;
    else if (e.key === "ArrowLeft") n = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") n = 0;
    else if (e.key === "End") n = tabs.length - 1;
    if (n < 0) return;
    e.preventDefault();
    onChange(tabs[n].id);
    refs.current[tabs[n].id]?.focus();
  };
  return (
    <div className="uitabs">
      <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKey}>
        {tabs.map((x) => (
          <button
            key={x.id}
            ref={(el) => { refs.current[x.id] = el; }}
            type="button"
            role="tab"
            id={`${base}-tab-${x.id}`}
            aria-selected={x.id === active}
            aria-controls={`${base}-panel`}
            tabIndex={x.id === active ? 0 : -1}
            className={`tab ${x.id === active ? "active" : ""}`}
            onClick={() => onChange(x.id)}
          >
            {x.label}
            {x.badge != null && <span className="tab-badge">{x.badge}</span>}
          </button>
        ))}
      </div>
      <div className="uitabs-panel" role="tabpanel" id={`${base}-panel`} aria-labelledby={`${base}-tab-${active}`}>{children}</div>
    </div>
  );
}
