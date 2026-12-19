// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { lazy, type ComponentType, type LazyExoticComponent } from "react";
import type { VizType, VizProps } from "./types";
import TableViz from "./TableViz";
import KpiCardViz from "./KpiCardViz";

// Os gráficos (recharts) são carregados sob demanda para ficarem em chunk próprio.
// Quem renderiza precisa de um <Suspense> ao redor.
export const BarChartViz = lazy(() => import("./BarChartViz"));
export const LineChartViz = lazy(() => import("./LineChartViz"));
export const AreaChartViz = lazy(() => import("./AreaChartViz"));
export const PieChartViz = lazy(() => import("./PieChartViz"));
export const DonutChartViz = lazy(() => import("./DonutChartViz"));
export { TableViz, KpiCardViz };
export { default as ChartTooltip } from "./ChartTooltip";
export { CHART_PALETTE, formatNumber, formatValue } from "./palette";
export type { VizType, VizConfig, QueryResult, VizProps } from "./types";

type VizComponent = ComponentType<VizProps> | LazyExoticComponent<ComponentType<VizProps>>;

const VIZ_COMPONENTS: Record<VizType, VizComponent> = {
  bar: BarChartViz,
  line: LineChartViz,
  area: AreaChartViz,
  pie: PieChartViz,
  donut: DonutChartViz,
  table: TableViz,
  kpi: KpiCardViz,
};

export function getVizComponent(vizType: VizType): VizComponent {
  return VIZ_COMPONENTS[vizType] ?? TableViz;
}
