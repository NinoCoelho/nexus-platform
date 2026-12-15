/** Gráfico inline de um bloco ```chart. Carregado sob demanda (recharts em chunk próprio). */
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { parseSpec, specPoints } from "./chartSpec";
import { useT } from "../../i18n";

const PALETTE = Array.from({ length: 8 }, (_, i) => `var(--rm-c${i + 1})`);
const TICK = { fontSize: 11, fill: "var(--text-muted)" };
const LINE = { stroke: "var(--border)" };
const TOOLTIP = {
  contentStyle: { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 },
  labelStyle: { color: "var(--text)" },
};

export default function ChartBlock({ code }: { code: string }) {
  const { t } = useT();
  let error: string | null = null;
  let spec: ReturnType<typeof parseSpec> = {};
  let points: ReturnType<typeof specPoints> = [];
  try {
    spec = parseSpec(code);
    points = specPoints(spec);
    if (!points.length) error = t("common.chart.empty");
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  }
  if (error) {
    return (
      <pre className="rm-error"><code>{`${t("common.chart.error", { error })}\n\n${code}`}</code></pre>
    );
  }

  const type = spec.type ?? "bar";
  const yName = spec.yLabel ?? spec.ySeriesLabel ?? spec.y ?? t("common.chart.value");
  const data = points.map((p) => ({ x: p.x, [yName]: p.y }));
  return (
    <figure className="rm-chart">
      {spec.title && <figcaption>{spec.title}</figcaption>}
      <ResponsiveContainer width="100%" height={280}>
        {type === "pie" ? (
          <PieChart>
            <Pie data={points} dataKey="y" nameKey="x" outerRadius={100} stroke="var(--surface)">
              {points.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}
            </Pie>
            <Tooltip {...TOOLTIP} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
          </PieChart>
        ) : type === "line" ? (
          <LineChart data={data} margin={{ top: 8, right: 16, left: 8, bottom: 8 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
            <XAxis dataKey="x" tick={TICK} axisLine={LINE} tickLine={LINE} label={spec.xLabel ? { value: spec.xLabel, position: "insideBottom", offset: -4, style: { fontSize: 11, fill: "var(--text-muted)" } } : undefined} />
            <YAxis tick={TICK} axisLine={LINE} tickLine={LINE} />
            <Tooltip {...TOOLTIP} />
            <Line type="monotone" dataKey={yName} stroke={PALETTE[0]} strokeWidth={2} dot={{ r: 3 }} />
          </LineChart>
        ) : (
          <BarChart data={data} margin={{ top: 8, right: 16, left: 8, bottom: 8 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
            <XAxis dataKey="x" tick={TICK} axisLine={LINE} tickLine={LINE} label={spec.xLabel ? { value: spec.xLabel, position: "insideBottom", offset: -4, style: { fontSize: 11, fill: "var(--text-muted)" } } : undefined} />
            <YAxis tick={TICK} axisLine={LINE} tickLine={LINE} />
            <Tooltip {...TOOLTIP} cursor={{ fill: "var(--hover)" }} />
            <Bar dataKey={yName} fill={PALETTE[0]} radius={[3, 3, 0, 0]} />
          </BarChart>
        )}
      </ResponsiveContainer>
    </figure>
  );
}
