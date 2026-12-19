// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { VizProps } from "./types";
import { formatValue } from "./palette";
import EmptyViz from "./EmptyViz";

export default function TableViz({ columns, rows, config }: VizProps) {
  if (!rows.length || !columns.length) return <EmptyViz height={100} />;

  const numFormat = config.number_format as string | undefined;

  return (
    <div className="aw-viz-table-wrap">
      <table className="aw-viz-table">
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col.name}>{col.name}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, ri) => (
            <tr key={ri}>
              {columns.map((col) => {
                const raw = row[col.name];
                const isNum = col.type === "number" || col.type === "integer" || col.type === "float";
                return (
                  <td key={col.name} className={isNum ? "aw-num" : undefined}>
                    {isNum ? formatValue(raw, numFormat) : raw != null ? String(raw) : "—"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
