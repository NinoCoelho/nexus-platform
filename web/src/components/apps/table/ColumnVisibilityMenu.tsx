// DataTableView — popover to show/hide individual columns.

import { useState } from "react";
import type { FieldSchema } from "../types/form";

interface Props {
  fields: FieldSchema[];
  hidden: Set<string>;
  onToggle: (name: string) => void;
}

export default function ColumnVisibilityMenu({ fields, hidden, onToggle }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <div className="at-dt-cols-menu">
      <button className="at-pill" onClick={() => setOpen((o) => !o)} title="Mostrar/ocultar colunas">
        Colunas ({fields.length - hidden.size}/{fields.length})
      </button>
      {open && (
        <div className="at-dt-cols-popover" onMouseLeave={() => setOpen(false)}>
          {fields.map((f) => (
            <label key={f.name} className="at-dt-cols-item">
              <input
                type="checkbox"
                checked={!hidden.has(f.name)}
                onChange={() => onToggle(f.name)}
              />
              <span>{f.label ?? f.name}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}
