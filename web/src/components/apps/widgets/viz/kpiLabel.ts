// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** KPI label rule (no React; tested in dashboards/approval.test.mjs). */

const norm = (s: string): string =>
  s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[_\-\s]+/g, " ").trim().toLowerCase();

/** The label only shows if it adds something: equal to the widget title (or to the humanized
 *  column name, `total_vendas` = "Total Vendas") it repeats the card header. */
export function shouldShowKpiLabel(label: string, widgetTitle?: string | null): boolean {
  const l = norm(label);
  if (!l) return false;
  return !widgetTitle || l !== norm(widgetTitle);
}
