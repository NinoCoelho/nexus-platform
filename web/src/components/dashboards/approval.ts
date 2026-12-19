// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Lógica pura de aprovação pendente e renomeação (sem React; testada em approval.test.mjs). */

export type RequestedMode = "public" | "restricted" | "private" | string;

export interface PendingApproval {
  reason: string;
  requestedMode: RequestedMode | null;
  /** Opcionais: só aparecem se o core informar o que mudou. */
  changedWidgets: string[];
  changedFiles: string[];
}

const strList = (v: unknown): string[] => (Array.isArray(v) ? v.map(String).filter(Boolean) : []);

/** Lê `publish_status.pending_approval` tolerando ausente/null/formato antigo (core sem o campo). */
export function derivePendingApproval(status: unknown): PendingApproval | null {
  const raw = status && typeof status === "object" ? (status as Record<string, unknown>).pending_approval : null;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const p = raw as Record<string, unknown>;
  const mode = typeof p.requested_mode === "string" && p.requested_mode ? p.requested_mode : null;
  return {
    reason: typeof p.reason === "string" ? p.reason.trim() : "",
    requestedMode: mode,
    changedWidgets: strList(p.changed_widgets ?? p.widgets),
    changedFiles: strList(p.changed_files ?? p.files),
  };
}

/** Item de lista com aprovação pendente (o campo pode vir direto ou dentro de `publish_status`). */
export function listItemPending(item: unknown): boolean {
  if (!item || typeof item !== "object") return false;
  const o = item as Record<string, unknown>;
  return !!(derivePendingApproval(o) ?? derivePendingApproval(o.publish_status));
}

export const TITLE_MAX = 80;
export type TitleCheck = { ok: true; title: string } | { ok: false; error: "empty" | "tooLong" };

/** Título do dashboard: sem espaços nas pontas, não vazio, até TITLE_MAX caracteres. */
export function validateTitle(raw: string): TitleCheck {
  const title = raw.trim();
  if (!title) return { ok: false, error: "empty" };
  if ([...title].length > TITLE_MAX) return { ok: false, error: "tooLong" };
  return { ok: true, title };
}

/** Aplica o resultado de um rename ao doc local. O slug é o endereço fixo: nunca muda ao renomear. */
export function applyRenamed<T extends { title: string; slug: string }>(doc: T, updated: { title?: unknown } | null | undefined): T {
  const title = typeof updated?.title === "string" && updated.title ? updated.title : doc.title;
  return { ...doc, title, slug: doc.slug };
}
