// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { FieldSchema } from "../types/form";
import RefCombobox from "../form/Combobox";

interface Props {
  field: FieldSchema;
  hostPath: string;
  value: unknown;
  onChange: (v: unknown) => void;
  onCommit: () => void;
  onCancel: () => void;
}

export default function RefEditor({ field, hostPath, value, onChange, onCommit, onCancel }: Props) {
  return (
    <RefCombobox
      field={field}
      hostPath={hostPath}
      value={value}
      onChange={onChange}
      className="at-dt-cell-input"
      autoFocus
      onBlur={onCommit}
      onKeyDown={(e) => {
        if (e.key === "Escape") { e.preventDefault(); onCancel(); }
      }}
    />
  );
}
