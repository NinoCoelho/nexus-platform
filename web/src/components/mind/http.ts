/** JSON sobre o gateway autenticado; erros viram Error com o `detail` do engine. */
import { appFetch, BASE } from "../apps/http";

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await appFetch(`${BASE}${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const j = (await res.json().catch(() => ({}))) as { detail?: unknown };
    throw new Error(typeof j.detail === "string" ? j.detail : `Erro ${res.status}`);
  }
  return (await res.json()) as T;
}

export const errMsg = (e: unknown): string => (e instanceof Error ? e.message : String(e));

/** ISO → "14/12 09:30"; vazio vira "—". */
export function fmtWhen(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function fmtDuration(ms?: number | null): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}
