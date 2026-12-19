// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** JSON over the authenticated gateway; errors become Error with the engine `detail`. */
import { appFetch, BASE, httpError } from "../apps/http";
import { errorMessage, fmtDate, t } from "../../i18n";

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await appFetch(`${BASE}${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    throw await httpError(res, t("mind.http.error", { status: res.status }));
  }
  return (await res.json()) as T;
}

export const errMsg = (e: unknown): string => errorMessage(e);

/** ISO → "14/12 09:30"; vazio vira "—". */
export function fmtWhen(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return fmtDate(d, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function fmtDuration(ms?: number | null): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}
