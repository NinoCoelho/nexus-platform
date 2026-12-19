// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// DataTableView — popover to show/hide individual columns.

import { useState } from "react";
import type { FieldSchema } from "../types/form";
import { useT } from "../../../i18n";

interface Props {
  fields: FieldSchema[];
  hidden: Set<string>;
  onToggle: (name: string) => void;
}

export default function ColumnVisibilityMenu({ fields, hidden, onToggle }: Props) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  return (
    <div className="at-dt-cols-menu">
      <button className="at-pill" onClick={() => setOpen((o) => !o)} title={t("apps.toolbar.colsTitle")}>
        {t("apps.toolbar.cols", { shown: fields.length - hidden.size, total: fields.length })}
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
