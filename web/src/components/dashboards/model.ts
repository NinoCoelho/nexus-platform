// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Pure dashboard-viewer logic (no React; tested in model.test.mjs). */

export const GRID_COLS = 12;
export const STALE_MS = 24 * 3600 * 1000;

export interface SnapshotWidget {
  id: string;
  type: string;
  title?: string;
  x: number;
  y: number;
  w: number;
  h: number;
  data: Record<string, unknown> | null;
  error?: string | null;
}

/** `data` of a `slides` widget (see slidesModel.ts): one slide per title, with duration computed in the core. */
export interface SlidesData {
  type: "slides";
  path: string;
  truncated?: boolean;
  interval: "auto" | "manual" | number;
  slides: import("./slidesModel").Slide[];
}

// Single app brand (admin → gateway → snapshot): see web/src/branding.ts.
export type { Branding } from "../../branding";
import type { Branding } from "../../branding";

export interface Snapshot {
  version?: number;
  slug: string;
  title: string;
  updated_at: string;
  refresh?: string;
  branding?: Branding | null;
  access?: { mode?: string };
  widgets: SnapshotWidget[];
}

const int = (v: unknown, fallback: number): number => {
  const n = Math.floor(Number(v));
  return Number.isFinite(n) ? n : fallback;
};

/** Reading order (y, then x): used in the DOM and in the compact single-column view. */
export function sortWidgets<T extends { id: string; x: number; y: number }>(ws: readonly T[]): T[] {
  return [...ws].sort((a, b) => int(a.y, 0) - int(b.y, 0) || int(a.x, 0) - int(b.x, 0) || a.id.localeCompare(b.id));
}

/** Position in the 12-column grid (1-based lines), with sanitized x/w/h. */
export function gridPlacement(w: Pick<SnapshotWidget, "x" | "y" | "w" | "h">) {
  const x = Math.min(GRID_COLS - 1, Math.max(0, int(w.x, 0)));
  const span = Math.min(GRID_COLS - x, Math.max(1, int(w.w, 1)));
  const y = Math.max(0, int(w.y, 0));
  const h = Math.max(1, int(w.h, 1));
  return { col: `${x + 1} / span ${span}`, row: `${y + 1} / span ${h}`, x, y, w: span, h };
}

const pad = (n: number) => String(n).padStart(2, "0");

/** "dd/MM/yyyy HH:mm" in the reader's timezone (or in `timeZone`, for tests). "" if invalid. */
export function formatStamp(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(d);
  const g = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  return `${pad(Number(g("day")))}/${pad(Number(g("month")))}/${g("year")} ${pad(Number(g("hour")))}:${pad(Number(g("minute")))}`;
}

/** Stale = `updated_at` older than the limit (worker stopped). Invalid date does not alarm. */
export function isStale(iso: string | null | undefined, now: number = Date.now(), limitMs: number = STALE_MS): boolean {
  if (!iso) return false;
  const t = new Date(iso).getTime();
  return Number.isFinite(t) && now - t > limitMs;
}

/** Refetch only if the version changed (or if there is no known version yet). */
export function versionChanged(current: unknown, next: unknown): boolean {
  if (next == null) return false;
  if (current == null) return true;
  return String(current) !== String(next);
}

/** Extracts the slug from `/d/<slug>` (with or without trailing slash); null for other paths. */
export function dashboardSlug(pathname: string): string | null {
  const m = /^\/d\/([A-Za-z0-9_-]+)\/?$/.exec(pathname);
  return m ? m[1] : null;
}

/** Source URL accepted only if https. */
export function safeFontUrl(url: string | null | undefined): string | null {
  return url && /^https:\/\//i.test(url) ? url : null;
}
