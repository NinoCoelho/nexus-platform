// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Normaliza o payload de um widget de gráfico do snapshot para o contrato dos viz compartilhados
 *  (colunas `{name,type}`, linhas-objeto, config com eixos). Sem React; testado em vizAdapter.test.mjs. */

export interface VizCol { name: string; type: string }
export type VizRow = Record<string, unknown>;
export interface NormalizedViz { columns: VizCol[]; rows: VizRow[]; config: Record<string, unknown> }

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const isNumLike = (v: unknown): boolean =>
  typeof v === "number" ? Number.isFinite(v) : typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v));

function toCols(raw: unknown): VizCol[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((c) => (typeof c === "string" ? { name: c, type: "" } : isObj(c) && c.name != null ? { name: String(c.name), type: String(c.type ?? "") } : null))
    .filter((c): c is VizCol => c !== null);
}

export function normalizeViz(data: Record<string, unknown>, vizType: string): NormalizedViz {
  let columns = toCols(data.columns);
  const rawRows = Array.isArray(data.rows) ? data.rows : [];
  if (!columns.length && isObj(rawRows[0])) columns = Object.keys(rawRows[0]).map((name) => ({ name, type: "" }));
  const rows: VizRow[] = rawRows.map((r) =>
    Array.isArray(r) ? Object.fromEntries(columns.map((c, i) => [c.name, r[i]])) : isObj(r) ? { ...r } : {},
  );
  const cfg: Record<string, unknown> = isObj(data.config) ? { ...data.config } : {};

  // Coluna numérica: valores presentes e todos numéricos (number ou string, ex.: HUGEINT).
  const numeric = columns.filter((c) => {
    const vals = rows.map((r) => r[c.name]).filter((v) => v != null && v !== "");
    return vals.length > 0 && vals.every(isNumLike);
  });
  const numNames = new Set(numeric.map((c) => c.name));
  // Converte as colunas numéricas (strings -> number) e marca o tipo p/ a tabela.
  for (const r of rows) for (const n of numNames) if (r[n] != null && r[n] !== "") r[n] = Number(r[n]);
  const typed = columns.map((c) => (numNames.has(c.name) && !["number", "integer", "float"].includes(c.type) ? { ...c, type: "number" } : c));

  const first = columns[0]?.name;
  const category = (columns.find((c) => !numNames.has(c.name)) ?? columns[0])?.name;
  const hasY = cfg.y_fields != null && (cfg.y_fields as unknown[]).length > 0 || !!cfg.y_field;
  if (vizType === "bar" || vizType === "line" || vizType === "area") {
    if (!cfg.x_field && category) cfg.x_field = category;
    if (!hasY) {
      const ys = numeric.map((c) => c.name).filter((n) => n !== cfg.x_field);
      if (ys.length) cfg.y_fields = ys;
    }
  } else if (vizType === "pie" || vizType === "donut") {
    if (!cfg.x_field && category) cfg.x_field = category;
    if (!cfg.y_field) {
      const y = numeric.find((c) => c.name !== cfg.x_field)?.name ?? numeric[0]?.name;
      if (y) cfg.y_field = y;
    }
    if (vizType === "donut") cfg.donut = true;
  } else if (vizType === "kpi") {
    if (!cfg.y_field && numeric[0]) cfg.y_field = numeric[0].name;
  } else if (!first) {
    /* table sem colunas: nada a inferir */
  }
  return { columns: typed, rows, config: cfg };
}
