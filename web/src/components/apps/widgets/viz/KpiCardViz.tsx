// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { VizProps } from "./types";
import { formatNumber, formatValue } from "./palette";
import EmptyViz from "./EmptyViz";
import { shouldShowKpiLabel } from "./kpiLabel";
import { useT } from "../../../../i18n";

export default function KpiCardViz({ rows, config }: VizProps) {
  const { t } = useT();
  const yField = config.y_field ?? "";
  const labelField = config.label_field ?? config.x_field ?? "";
  const trendField = config.trend_field ?? "";
  const numFormat = config.number_format as string | undefined;

  const firstRow = rows[0];
  if (!firstRow) return <EmptyViz height={100} label={t("apps.viz.noDataShort")} />;

  // Sem `y_field` configurado (o agente e o SQL simples costumam omitir),
  // the KPI uses the first numeric column instead of showing "—".
  const valueKey = yField && yField in firstRow
    ? yField
    : (Object.keys(firstRow).find((k) => typeof firstRow[k] === "number" || (firstRow[k] !== "" && firstRow[k] != null && !Number.isNaN(Number(firstRow[k])))) ?? yField);
  const mainValue = firstRow[valueKey];
  const numValue = typeof mainValue === "number" ? mainValue : parseFloat(String(mainValue ?? ""));
  const displayValue = Number.isNaN(numValue) ? String(mainValue ?? "—") : formatValue(numValue, numFormat);
  const label = String(firstRow[labelField] ?? config.title ?? valueKey);

  // Inside a dashboard the widget title is already in the header: do not repeat the label.
  const showLabel = shouldShowKpiLabel(label, typeof config.widget_title === "string" ? config.widget_title : null);

  let trend: "up" | "down" | null = null;
  let trendDelta = 0;
  if (trendField && rows.length >= 2) {
    const prev = Number(rows[1][trendField] ?? 0);
    const curr = Number(rows[0][trendField] ?? 0);
    trendDelta = curr - prev;
    if (trendDelta > 0) trend = "up";
    else if (trendDelta < 0) trend = "down";
  }

  return (
    <div className="aw-kpi">
      {showLabel && <div className="aw-kpi-label">{label}</div>}
      <div className="aw-kpi-value">{displayValue}</div>
      {trend && (
        <div className={`aw-kpi-trend aw-kpi-trend--${trend}`}>
          <span>{trend === "up" ? "↑" : "↓"}</span>
          <span>{formatNumber(Math.abs(trendDelta))}</span>
        </div>
      )}
    </div>
  );
}
