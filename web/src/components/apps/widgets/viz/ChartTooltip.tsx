// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { formatValue } from "./palette";

interface TooltipPayloadEntry {
  name: string;
  value: number;
  color: string;
  dataKey: string;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: TooltipPayloadEntry[];
  label?: string;
  numberFormat?: string;
}

export default function ChartTooltip({ active, payload, label, numberFormat }: CustomTooltipProps) {
  if (!active || !payload?.length) return null;
  return (
    <div className="aw-tooltip">
      {label != null && <div className="aw-tooltip-label">{label}</div>}
      {payload.map((entry) => (
        <div key={entry.dataKey} className="aw-tooltip-row">
          <span className="aw-tooltip-dot" style={{ background: entry.color }} />
          <span className="aw-tooltip-name">{entry.name}:</span>
          <span className="aw-tooltip-value">{formatValue(entry.value, numberFormat)}</span>
        </div>
      ))}
    </div>
  );
}

export function createTooltipProps(numberFormat?: string): Record<string, unknown> {
  return { numberFormat };
}
