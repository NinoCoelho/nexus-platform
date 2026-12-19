// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Atualização automática por tempo (sem React; testada em refreshModel.test.mjs). */

export const REFRESH_VALUES = ["off", "30s", "1m", "5m", "15m", "1h"] as const;
export type RefreshValue = (typeof REFRESH_VALUES)[number];
/** Widget: herda do dashboard (padrão) ou um valor próprio. */
export type WidgetRefresh = "inherit" | RefreshValue;

export const isRefreshValue = (v: unknown): v is RefreshValue => REFRESH_VALUES.includes(v as RefreshValue);

/** Valor do dashboard; ausente/inválido (core antigo) = "off". */
export const normDashboardRefresh = (v: unknown): RefreshValue => (isRefreshValue(v) ? v : "off");

/** `config.refresh` do widget; ausente/inválido = "inherit". */
export const widgetRefreshOf = (config: Record<string, unknown> | undefined): WidgetRefresh => {
  const v = config?.refresh;
  return isRefreshValue(v) ? v : "inherit";
};

/** Valor efetivo de um widget: o próprio, ou o do dashboard quando herda. */
export const effectiveRefresh = (widget: WidgetRefresh, dashboard: RefreshValue): RefreshValue =>
  widget === "inherit" ? dashboard : widget;

/** Aplica a escolha do formulário ao config: "inherit" remove a chave (preserva o resto). */
export function applyWidgetRefresh(config: Record<string, unknown>, r: WidgetRefresh): Record<string, unknown> {
  const out = { ...config };
  if (r === "inherit") delete out.refresh; else out.refresh = r;
  return out;
}

/** Chave i18n do rótulo de um valor. */
export const refreshKey = (v: RefreshValue) => `dashboards.refresh.v.${v}`;
