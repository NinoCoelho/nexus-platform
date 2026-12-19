// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Time-based automatic refresh (no React; tested in refreshModel.test.mjs). */

export const REFRESH_VALUES = ["off", "30s", "1m", "5m", "15m", "1h"] as const;
export type RefreshValue = (typeof REFRESH_VALUES)[number];
/** Widget: inherits from the dashboard (default) or has its own value. */
export type WidgetRefresh = "inherit" | RefreshValue;

export const isRefreshValue = (v: unknown): v is RefreshValue => REFRESH_VALUES.includes(v as RefreshValue);

/** Dashboard value; absent/invalid (old core) = "off". */
export const normDashboardRefresh = (v: unknown): RefreshValue => (isRefreshValue(v) ? v : "off");

/** Widget `config.refresh`; absent/invalid = "inherit". */
export const widgetRefreshOf = (config: Record<string, unknown> | undefined): WidgetRefresh => {
  const v = config?.refresh;
  return isRefreshValue(v) ? v : "inherit";
};

/** Effective value of a widget: its own, or the dashboard's when inheriting. */
export const effectiveRefresh = (widget: WidgetRefresh, dashboard: RefreshValue): RefreshValue =>
  widget === "inherit" ? dashboard : widget;

/** Applies the form choice to the config: "inherit" removes the key (keeps the rest). */
export function applyWidgetRefresh(config: Record<string, unknown>, r: WidgetRefresh): Record<string, unknown> {
  const out = { ...config };
  if (r === "inherit") delete out.refresh; else out.refresh = r;
  return out;
}

/** i18n key of a value's label. */
export const refreshKey = (v: RefreshValue) => `dashboards.refresh.v.${v}`;
