// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Lógica pura do seletor de grupos/usuários (diretório do gateway): sem React nem rede.

export interface DirItem { id: string; label: string; sub?: string }

/** Usuários exigem ao menos 2 caracteres (o gateway devolve 422 `query_too_short` abaixo disso). */
export const MIN_QUERY = 2;
export const DEBOUNCE_MS = 250;

export const canSearch = (q: string, min = MIN_QUERY): boolean => q.trim().length >= min;

export function mapGroups(rows: { id: string; name: string }[]): DirItem[] {
  return rows.map((g) => ({ id: g.id, label: g.name || g.id }));
}

export function mapUsers(rows: { id: string; display_name?: string | null; email?: string | null }[]): DirItem[] {
  return rows.map((u) => {
    const name = (u.display_name ?? "").trim();
    const email = (u.email ?? "").trim();
    return { id: u.id, label: name || email || u.id, sub: name && email ? email : undefined };
  });
}

/** Guarda o rótulo de tudo que já foi visto; o que já existe só é sobrescrito por um item mais novo. */
export function mergeLabels(known: Record<string, DirItem>, items: DirItem[]): Record<string, DirItem> {
  const out = { ...known };
  for (const it of items) out[it.id] = it;
  return out;
}

/** Item para exibir um ID selecionado; se nunca foi visto, mostra o próprio ID. */
export const resolveItem = (known: Record<string, DirItem>, id: string): DirItem => known[id] ?? { id, label: id };

export const chipText = (it: DirItem): string => (it.sub ? `${it.label} (${it.sub})` : it.label);

/** Alterna um ID na seleção preservando a ordem e sem duplicar. */
export const toggleId = (value: string[], id: string): string[] =>
  value.includes(id) ? value.filter((x) => x !== id) : [...value, id];

/** Opções ainda não selecionadas, na ordem recebida. */
export const selectable = (options: DirItem[], value: string[]): DirItem[] => options.filter((o) => !value.includes(o.id));

/** Forma enviada em `access.groups` / `access.users`: IDs únicos, sem vazios. */
export function serializeIds(value: string[]): string[] {
  return [...new Set(value.map((v) => v.trim()).filter(Boolean))];
}

/** Próximo índice ativo com setas (circular); -1 = nenhum. */
export function moveActive(cur: number, len: number, key: "ArrowDown" | "ArrowUp"): number {
  if (len <= 0) return -1;
  if (key === "ArrowDown") return cur < 0 || cur >= len - 1 ? 0 : cur + 1;
  return cur <= 0 ? len - 1 : cur - 1;
}

/** Debounce com cancelamento (a busca de usuários espera o usuário parar de digitar). */
export function debounce<A extends unknown[]>(fn: (...a: A) => void, ms: number) {
  let h: ReturnType<typeof setTimeout> | undefined;
  const d = (...a: A) => { if (h) clearTimeout(h); h = setTimeout(() => { h = undefined; fn(...a); }, ms); };
  d.cancel = () => { if (h) clearTimeout(h); h = undefined; };
  return d;
}

export type DirErrorKind = "forbidden" | "rate" | "short" | "auth" | "other";
export function dirErrorKind(status: number): DirErrorKind {
  return status === 403 ? "forbidden" : status === 429 ? "rate" : status === 422 ? "short" : status === 401 ? "auth" : "other";
}
