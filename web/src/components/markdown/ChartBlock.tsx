// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Gráfico inline de um bloco ```chart. Carregado sob demanda (recharts em chunk próprio). */
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from "recharts";
import { parseSpec, specPoints, tableSeries, toNumber, type ChartSpec, type MdTable, type TableSeries } from "./chartSpec";
import { useT } from "../../i18n";

const PALETTE = Array.from({ length: 8 }, (_, i) => `var(--rm-c${i + 1})`);
const TICK = { fontSize: 11, fill: "var(--text-muted)" };
const LINE = { stroke: "var(--border)" };
const TOOLTIP = {
  contentStyle: { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 },
  labelStyle: { color: "var(--text)" },
};
const MARGIN = { top: 8, right: 16, left: 8, bottom: 8 };

function resolve(spec: ChartSpec, table: MdTable | undefined, noValue: string): TableSeries {
  if (spec.from === "table") {
    if (!table) throw new Error("`from: table` precisa de uma tabela logo acima do gráfico");
    return tableSeries(spec, table);
  }
  const yName = spec.yLabel ?? spec.ySeriesLabel ?? spec.y ?? noValue;
  const points = specPoints(spec);
  return { series: [yName], data: points.map((p) => ({ x: p.x, [yName]: p.y })) };
}

export default function ChartBlock({ code, table, spec: given }: { code?: string; table?: MdTable; spec?: ChartSpec }) {
  const { t } = useT();
  let error: string | null = null;
  let spec: ChartSpec = given ?? {};
  let res: TableSeries = { data: [], series: [] };
  try {
    spec = given ?? parseSpec(code ?? "");
    res = resolve(spec, table, t("common.chart.value"));
    if (!res.data.length) error = t("common.chart.empty");
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  }
  if (error) {
    return (
      <pre className="rm-error"><code>{`${t("common.chart.error", { error })}${code ? `\n\n${code}` : ""}`}</code></pre>
    );
  }

  const type = spec.type ?? "bar";
  const { data, series } = res;
  const xAxis = (
    <XAxis dataKey="x" tick={TICK} axisLine={LINE} tickLine={LINE} label={spec.xLabel ? { value: spec.xLabel, position: "insideBottom", offset: -4, style: { fontSize: 11, fill: "var(--text-muted)" } } : undefined} />
  );
  const legend = series.length > 1 ? <Legend wrapperStyle={{ fontSize: 12 }} /> : null;
  const grid = <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />;
  const yAxis = <YAxis tick={TICK} axisLine={LINE} tickLine={LINE} />;

  let chart;
  if (type === "pie") {
    const s0 = series[0];
    chart = (
      <PieChart>
        <Pie data={data} dataKey={s0} nameKey="x" outerRadius={100} stroke="var(--surface)">
          {data.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}
        </Pie>
        <Tooltip {...TOOLTIP} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
      </PieChart>
    );
  } else if (type === "scatter") {
    const pts = data.map((d) => ({ x: toNumber(String(d.x)) ?? NaN, y: d[series[0]] as number })).filter((p) => Number.isFinite(p.x));
    chart = (
      <ScatterChart margin={MARGIN}>
        {grid}
        <XAxis dataKey="x" type="number" name={spec.x ?? "x"} tick={TICK} axisLine={LINE} tickLine={LINE} />
        <YAxis dataKey="y" type="number" name={series[0]} tick={TICK} axisLine={LINE} tickLine={LINE} />
        <Tooltip {...TOOLTIP} cursor={{ strokeDasharray: "3 3" }} />
        <Scatter data={pts} fill={PALETTE[0]} />
      </ScatterChart>
    );
  } else if (type === "line") {
    chart = (
      <LineChart data={data} margin={MARGIN}>
        {grid}{xAxis}{yAxis}<Tooltip {...TOOLTIP} />{legend}
        {series.map((s, i) => <Line key={s} type="monotone" dataKey={s} stroke={PALETTE[i % 8]} strokeWidth={2} dot={{ r: 3 }} />)}
      </LineChart>
    );
  } else if (type === "area") {
    chart = (
      <AreaChart data={data} margin={MARGIN}>
        {grid}{xAxis}{yAxis}<Tooltip {...TOOLTIP} />{legend}
        {series.map((s, i) => <Area key={s} type="monotone" dataKey={s} stroke={PALETTE[i % 8]} fill={PALETTE[i % 8]} fillOpacity={0.25} strokeWidth={2} />)}
      </AreaChart>
    );
  } else {
    const stacked = type === "stacked-bar";
    chart = (
      <BarChart data={data} margin={MARGIN}>
        {grid}{xAxis}{yAxis}<Tooltip {...TOOLTIP} cursor={{ fill: "var(--hover)" }} />{legend}
        {series.map((s, i) => <Bar key={s} dataKey={s} fill={PALETTE[i % 8]} stackId={stacked ? "a" : undefined} radius={stacked ? undefined : [3, 3, 0, 0]} />)}
      </BarChart>
    );
  }
  return (
    <figure className="rm-chart">
      {spec.title && <figcaption>{spec.title}</figcaption>}
      <ResponsiveContainer width="100%" height={280}>{chart}</ResponsiveContainer>
    </figure>
  );
}
