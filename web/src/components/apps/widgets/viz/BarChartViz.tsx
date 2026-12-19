// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from "recharts";
import type { VizProps } from "./types";
import { CHART_PALETTE, AXIS_TICK, AXIS_LINE } from "./palette";
import ChartTooltip from "./ChartTooltip";
import EmptyViz from "./EmptyViz";

export default function BarChartViz({ rows, config, height = 280 }: VizProps) {
  if (!rows.length) return <EmptyViz height={height} />;

  const xField = config.x_field ?? "";
  const yFields = config.y_fields ?? (config.y_field ? [config.y_field] : []);
  if (!yFields.length) return <EmptyViz height={height} />;

  const horizontal = config.horizontal === true;
  const showGrid = config.show_grid !== false;
  const CategoryAxis = horizontal ? YAxis : XAxis;
  const ValueAxis = horizontal ? XAxis : YAxis;

  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart
        data={rows}
        layout={horizontal ? "vertical" : "horizontal"}
        margin={{ top: 8, right: 16, left: 8, bottom: 8 }}
      >
        {showGrid && <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />}
        <CategoryAxis dataKey={xField} tick={AXIS_TICK} axisLine={AXIS_LINE} tickLine={AXIS_LINE} type="category" />
        <ValueAxis
          tick={AXIS_TICK}
          axisLine={AXIS_LINE}
          tickLine={AXIS_LINE}
          label={
            config.y_label
              ? { value: config.y_label, position: "insideLeft", angle: -90, style: { fontSize: 11, fill: "var(--text-muted)" } }
              : undefined
          }
          type="number"
        />
        <Tooltip
          content={<ChartTooltip numberFormat={config.number_format as string | undefined} />}
          cursor={{ fill: "var(--hover)", opacity: 0.5 }}
        />
        {yFields.length > 1 && <Legend wrapperStyle={{ fontSize: 11, color: "var(--text-muted)" }} />}
        {yFields.map((field, i) => (
          <Bar
            key={field}
            dataKey={field}
            fill={CHART_PALETTE[i % CHART_PALETTE.length]}
            stackId={config.stacked ? "stack" : undefined}
            radius={[2, 2, 0, 0]}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}
