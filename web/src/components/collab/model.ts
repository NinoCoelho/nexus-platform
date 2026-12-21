// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Collaboration screen model (pure): roles, grants, inbox items, folder-access reports.

export type Role = "reader" | "editor" | "manager";
export const ROLES: Role[] = ["reader", "editor", "manager"];
const RANK: Record<Role, number> = { reader: 1, editor: 2, manager: 3 };

export const roleRank = (r: string | null | undefined): number => (r && r in RANK ? RANK[r as Role] : 0);
export const canWrite = (r: string | null | undefined): boolean => roleRank(r) >= RANK.editor;
export const canManage = (r: string | null | undefined): boolean => roleRank(r) >= RANK.manager;

export type InboxItem = {
  id: number; kind: string; title: string; body: string; created_at: string; read_at: string | null;
  ref: Record<string, unknown>;
};

/** i18n key suffix for an inbox kind; unknown kinds fall back to a generic label. */
export function inboxKindKey(kind: string): "request" | "decision" | "assignment" | "skill" | "other" {
  switch (kind) {
    case "shared_access_request": return "request";
    case "shared_access_decision": return "decision";
    case "assignment": return "assignment";
    case "skill_shared": return "skill";
    default: return "other";
  }
}

/** Where clicking an inbox item should lead (requests are decided inline in the inbox itself). */
export function inboxTarget(item: InboxItem): { tab: "folders" | "skills" | "none"; vaultPath?: string } {
  const k = inboxKindKey(item.kind);
  if (k === "request") return { tab: "none" };
  if (k === "skill") return { tab: "skills" };
  if (k === "decision") return { tab: "folders" };
  const path = typeof item.ref.path === "string" ? item.ref.path : "";
  if (k === "assignment" && path) return { tab: "none", vaultPath: path };
  return { tab: "none" };
}

export const unreadCount = (items: InboxItem[]): number => items.filter((i) => !i.read_at).length;

export type FolderAccess = { folder: string; role_needed: Role; status: string; users: string[] };

/** Report rows that still need someone's action (granted ones are done). */
export const pendingAccess = (rows: FolderAccess[]): FolderAccess[] => rows.filter((r) => r.status !== "granted");

export type Grant = { subject_type: "user" | "group" | "*"; subject_id: string; role: Role };

/** Short, stable label for a grant subject; ``names`` maps ids to display names. */
export function subjectLabel(g: Pick<Grant, "subject_type" | "subject_id">, names: Record<string, string>): string {
  if (g.subject_type === "*") return "*";
  return names[`${g.subject_type}:${g.subject_id}`] ?? g.subject_id;
}

/** Folder names are validated by the gateway; this mirrors it so the form can disable early. */
export function validFolderName(name: string): boolean {
  const n = name.trim();
  return /^[^\W_][\w .-]{0,63}$/u.test(n) && !n.includes("..") && !n.endsWith(".");
}

/** Path of a file inside a shared folder as the vault shows it. */
export const sharedPath = (name: string): string => `Shared/${name}`;

// --- presentation helpers -------------------------------------------------------

export type Subject = { type: "user" | "group" | "*"; id: string; label: string };

export type Grantee = Grant & { label?: string };

/** What to show for a grantee: the server's label (e-mail, group name) and never a raw id when avoidable. */
export function granteeName(g: Pick<Grantee, "subject_type" | "subject_id" | "label">, everyone: string): string {
  if (g.subject_type === "*") return everyone;
  return g.label || g.subject_id;
}

/** Up to two letters for an avatar bubble ("ana.silva@x.com" -> "AS"). */
export function initials(label: string): string {
  const base = label.split("@")[0].trim();
  const parts = base.split(/[\s._-]+/).filter(Boolean);
  const raw = parts.length > 1 ? parts[0][0] + parts[1][0] : base.slice(0, 2);
  return (raw || "?").toUpperCase();
}

export type RelTime = { key: "now" | "min" | "hour" | "day" | "date"; n: number };

/** Coarse "x ago" bucket; older than a week falls back to the plain date. */
export function relativeTime(iso: string, now: number = Date.now()): RelTime {
  const t = Date.parse(iso.includes("T") && !/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? `${iso}Z` : iso);
  if (Number.isNaN(t)) return { key: "date", n: 0 };
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return { key: "now", n: 0 };
  if (s < 3600) return { key: "min", n: Math.floor(s / 60) };
  if (s < 86400) return { key: "hour", n: Math.floor(s / 3600) };
  if (s < 7 * 86400) return { key: "day", n: Math.floor(s / 86400) };
  return { key: "date", n: 0 };
}

/** The user's own custom skills that are not shared yet (what the "share a skill" menu offers). */
export function shareableSkills(
  all: { name: string; trust?: string }[], shared: { name: string }[],
): { name: string }[] {
  const taken = new Set(shared.map((s) => s.name));
  return all.filter((s) => (s.trust ?? "user") === "user" && !taken.has(s.name)).map((s) => ({ name: s.name }));
}

/** Plain-language summary of a share list: "Ana, Ops +2". */
export function sharedWithSummary(names: string[], max = 3): { shown: string[]; more: number } {
  return { shown: names.slice(0, max), more: Math.max(0, names.length - max) };
}

/** Pending requests first (newest decision needed), already-decided after. */
export const pendingFirst = <T extends { status: string }>(rows: T[]): T[] =>
  [...rows].sort((a, b) => Number(b.status === "pending") - Number(a.status === "pending"));
