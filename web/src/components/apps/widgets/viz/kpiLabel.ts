// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Regra do rótulo do KPI (sem React; testada em dashboards/approval.test.mjs). */

const norm = (s: string): string =>
  s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[_\-\s]+/g, " ").trim().toLowerCase();

/** O rótulo só aparece se acrescentar algo: igual ao título do widget (ou ao nome de coluna
 *  humanizado, `total_vendas` = "Total Vendas") repete o cabeçalho do cartão. */
export function shouldShowKpiLabel(label: string, widgetTitle?: string | null): boolean {
  const l = norm(label);
  if (!l) return false;
  return !widgetTitle || l !== norm(widgetTitle);
}
