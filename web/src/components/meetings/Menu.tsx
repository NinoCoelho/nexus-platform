// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { Button } from "../Button";

export interface MenuItem { label: string; onSelect: () => void; danger?: boolean }

/** The secondary actions of a meeting, out of the way of the primary one. */
export default function Menu({ label, items }: { label: string; items: MenuItem[] }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);
  return (
    <div className="mt-menu" ref={root}>
      <Button size="compact" aria-label={label} title={label} aria-expanded={open} onClick={() => setOpen((v) => !v)}><MoreHorizontal size={16} /></Button>
      {open && (
        <ul>
          {items.map((x) => (
            <li key={x.label}>
              <button type="button" className={x.danger ? "is-danger" : ""} onClick={() => { setOpen(false); x.onSelect(); }}>{x.label}</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
