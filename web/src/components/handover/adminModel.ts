// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure logic of the Admin > Offboarding screens (no React/DOM).

export type AdminUser = { id: string; email: string; role: string; status: string };
export type AdminGrant = {
  id: string; source_user_id: string; recipient_user_id: string; recipient_email: string;
  granted_by: string; reason: string; include_history: boolean; created_at: string; revoked_at: string | null;
};
export type AuditRow = {
  id: number; ts: string; actor: string; target_user: string; recipient: string;
  action: string; reason: string; detail_json: string; op_id: string;
};

/** Only a disabled non-master account can be offboarded. */
export function canOffboard(u: Pick<AdminUser, "role" | "status">): boolean {
  return u.role !== "master" && u.status === "disabled";
}

/** Offboarded accounts are never re-enabled (the gateway answers 409 account_offboarded). */
export function canToggleStatus(u: Pick<AdminUser, "role" | "status">): boolean {
  return u.role !== "master" && u.status !== "offboarded";
}

export function isActiveGrant(g: Pick<AdminGrant, "revoked_at">): boolean {
  return !g.revoked_at;
}

/** Active users that may still receive a grant on `sourceId` (no active grant yet). */
export function recipientCandidates(
  users: readonly AdminUser[], sourceId: string, grants: readonly AdminGrant[],
): AdminUser[] {
  const taken = new Set(grants.filter(isActiveGrant).map((g) => g.recipient_user_id));
  return users
    .filter((u) => u.status === "active" && u.id !== sourceId && !taken.has(u.id))
    .sort((a, b) => a.email.localeCompare(b.email));
}

export function confirmEmailMatches(typed: string, email: string): boolean {
  return typed.trim() !== "" && typed.trim().toLowerCase() === email.trim().toLowerCase();
}

export function reasonValid(reason: string, max = 2000): boolean {
  const r = reason.trim();
  return r.length > 0 && r.length <= max;
}

export function parseAuditDetail(row: Pick<AuditRow, "detail_json">): Record<string, unknown> {
  try {
    const v: unknown = JSON.parse(row.detail_json || "{}");
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** Best label for an id in the audit table: current e-mail, else the e-mail copied
 * into the audit detail (deleted accounts), else a short id. */
export function auditLabel(id: string, users: readonly AdminUser[], row?: AuditRow): string {
  if (!id) return "—";
  const u = users.find((x) => x.id === id);
  if (u) return u.email;
  const d = row ? parseAuditDetail(row) : {};
  const hint = id === row?.target_user ? d.email ?? d.source_email : id === row?.recipient ? d.recipient_email : undefined;
  return typeof hint === "string" && hint ? hint : id.slice(0, 8);
}

/** Every action except the (noisy) browsing summaries. */
export const AUDIT_ACTIONS_QUIET = "offboard,handover_grant,handover_revoke,handover_import,user_delete_started,user_delete,user_delete_failed";

export function auditQuery(userId: string, limit = 200, opts: { showBrowse?: boolean; beforeId?: number } = {}): string {
  const p = new URLSearchParams({ limit: String(limit) });
  if (userId) p.set("user_id", userId);
  if (!opts.showBrowse) p.set("action", AUDIT_ACTIONS_QUIET);
  if (opts.beforeId != null) p.set("before_id", String(opts.beforeId));
  return p.toString();
}
