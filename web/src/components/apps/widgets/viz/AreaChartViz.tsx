// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from "recharts";
import type { VizProps } from "./types";
import { CHART_PALETTE, AXIS_TICK, AXIS_LINE } from "./palette";
import ChartTooltip from "./ChartTooltip";
import EmptyViz from "./EmptyViz";

export default function AreaChartViz({ rows, config, height = 280 }: VizProps) {
  if (!rows.length) return <EmptyViz height={height} />;

  const xField = config.x_field ?? "";
  const yFields = config.y_fields ?? (config.y_field ? [config.y_field] : []);
  if (!yFields.length) return <EmptyViz height={height} />;

  const showGrid = config.show_grid !== false;

  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={rows} margin={{ top: 8, right: 16, left: 8, bottom: 8 }}>
        {showGrid && <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />}
        <XAxis dataKey={xField} tick={AXIS_TICK} axisLine={AXIS_LINE} tickLine={AXIS_LINE} />
        <YAxis
          tick={AXIS_TICK}
          axisLine={AXIS_LINE}
          tickLine={AXIS_LINE}
          label={
            config.y_label
              ? { value: config.y_label, position: "insideLeft", angle: -90, style: { fontSize: 11, fill: "var(--text-muted)" } }
              : undefined
          }
        />
        <Tooltip content={<ChartTooltip numberFormat={config.number_format as string | undefined} />} />
        {yFields.length > 1 && <Legend wrapperStyle={{ fontSize: 11, color: "var(--text-muted)" }} />}
        {yFields.map((field, i) => {
          const color = CHART_PALETTE[i % CHART_PALETTE.length];
          return (
            <Area
              key={field}
              type="monotone"
              dataKey={field}
              stroke={color}
              fill={color}
              fillOpacity={0.15}
              stackId={config.stacked ? "stack" : undefined}
              strokeWidth={2}
            />
          );
        })}
      </AreaChart>
    </ResponsiveContainer>
  );
}
