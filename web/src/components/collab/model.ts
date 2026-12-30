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
  ref: Record<string, unknown>; actor_email?: string;
};

/** i18n key suffix for an inbox kind; unknown kinds fall back to a generic label. */
export function inboxKindKey(
  kind: string,
): "request" | "decision" | "assignment" | "completion" | "skill" | "access" | "comment" | "other" {
  switch (kind) {
    case "completion": return "completion";
    case "shared_access_request": return "request";
    case "shared_access_decision": return "decision";
    case "assignment": return "assignment";
    case "skill_shared": return "skill";
    case "shared_access_change": return "access";
    case "comment": return "comment";
    default: return "other";
  }
}

export type InboxTarget = {
  tab: "folders" | "skills" | "none"; vaultPath?: string; card?: { path: string; id: string }; folderId?: string;
};

const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** Where clicking an inbox item should lead (requests are decided inline in the inbox itself). */
export function inboxTarget(item: InboxItem): InboxTarget {
  const k = inboxKindKey(item.kind);
  if (k === "request") return { tab: "none" };
  if (k === "skill") return { tab: "skills" };
  if (k === "decision") {
    // A denied request leaves nothing to open inside the folder.
    const folderId = item.ref.status === "denied" ? "" : str(item.ref.folder_id);
    return folderId ? { tab: "folders", folderId } : { tab: "folders" };
  }
  if (k === "access") {
    const folderId = item.ref.change === "removed" ? "" : str(item.ref.folder_id);
    return folderId ? { tab: "folders", folderId } : { tab: "folders" };
  }
  const path = str(item.ref.path);
  if ((k === "assignment" || k === "completion" || k === "comment") && path) {
    const id = str(item.ref.item_id);
    if (item.ref.item_kind === "kanban_card" && id) return { tab: "none", card: { path, id } };
    return { tab: "none", vaultPath: path };
  }
  return { tab: "none" };
}

export const FEED_FILTERS = ["all", "assignment", "comment", "completion", "decision", "access", "skill"] as const;
export type FeedFilter = (typeof FEED_FILTERS)[number];

const FILTER_KINDS: Record<Exclude<FeedFilter, "all">, string> = {
  assignment: "assignment", comment: "comment", completion: "completion", decision: "shared_access_decision",
  access: "shared_access_change", skill: "skill_shared",
};
// Access requests are decided in their own block, so "all" leaves them out of the pages.
const ALL_KINDS = Object.values(FILTER_KINDS).join(",");

/** Query string of one activity page (``before`` = id of the oldest row already shown). */
export function activityQuery(filter: FeedFilter, q: string, limit: number, before?: number): string {
  const p = new URLSearchParams({ limit: String(limit), kind: filter === "all" ? ALL_KINDS : FILTER_KINDS[filter] });
  if (q.trim()) p.set("q", q.trim());
  if (before) p.set("before_id", String(before));
  return p.toString();
}

export type DayGroup = { day: string; label: "today" | "yesterday" | "date"; items: InboxItem[] };

const localIso = (d: Date): string =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Consecutive rows of the same local day (the list is already newest first). */
export function groupByDay(items: InboxItem[], now: Date = new Date()): DayGroup[] {
  const today = localIso(now);
  const yesterday = localIso(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1));
  const out: DayGroup[] = [];
  for (const it of items) {
    const at = it.created_at;
    const t = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(at) ? at : `${at}Z`);
    const day = Number.isNaN(t.getTime()) ? at.slice(0, 10) : localIso(t);
    const last = out[out.length - 1];
    if (last && last.day === day) last.items.push(it);
    else out.push({ day, label: day === today ? "today" : day === yesterday ? "yesterday" : "date", items: [it] });
  }
  return out;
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
  return all.filter((s) => s.trust !== "builtin" && s.trust !== "shared" && !taken.has(s.name)).map((s) => ({ name: s.name }));
}

/** Plain-language summary of a share list: "Ana, Ops +2". */
export function sharedWithSummary(names: string[], max = 3): { shown: string[]; more: number } {
  return { shown: names.slice(0, max), more: Math.max(0, names.length - max) };
}

/** Pending requests first (newest decision needed), already-decided after. */
export const pendingFirst = <T extends { status: string }>(rows: T[]): T[] =>
  [...rows].sort((a, b) => Number(b.status === "pending") - Number(a.status === "pending"));


// --- overview (pending work, board indicators, activity) ---------------------------

/** One thing waiting on the signed-in person: a card or a calendar event. */
export type PendingItem = {
  key: string; kind: "card" | "event"; title: string; origin: string; due: string | null;
  path: string; id: string;
  /** Card: lane it sits in. Event: UTC start of this occurrence (recurring). */
  laneId?: string; occurrence?: string;
};

type CardHitLike = { path: string; board_title: string; lane_id: string; card_id: string; title: string; due?: string | null };
type EventLike = { path?: string; calendar_title?: string; id: string; title: string; start: string; occurrence_start?: string; rrule?: string | null };

/** Date part ("YYYY-MM-DD") of an ISO date/instant, or null. */
export const dayOf = (iso: string | null | undefined): string | null => (iso && /^\d{4}-\d{2}-\d{2}/.test(iso) ? iso.slice(0, 10) : null);

/**
 * Recurring events expand into one hit per occurrence; the overview lists a series once, at its
 * next occurrence (from `today` on, when given): a missed instance of a series is not a late task.
 */
function collapseSeries(events: EventLike[], today?: string): EventLike[] {
  const seen = new Set<string>();
  const out: EventLike[] = [];
  const day = (e: EventLike) => dayOf(e.occurrence_start ?? e.start) ?? "";
  const sorted = events.map((e, i) => ({ e, i })).sort((a, b) => (day(a.e) < day(b.e) ? -1 : day(a.e) > day(b.e) ? 1 : a.i - b.i));
  for (const { e } of sorted) {
    if (!e.rrule) { out.push(e); continue; }
    if (today && day(e) < today) continue;
    const key = `${e.path}:${e.id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(e);
  }
  return out;
}

/** Cards + events merged, soonest due first, undated last (stable within ties). */
export function pendingItems(cards: CardHitLike[], events: EventLike[], today?: string): PendingItem[] {
  const rows: PendingItem[] = [
    ...cards.map((c): PendingItem => ({
      key: `c:${c.path}:${c.card_id}`, kind: "card", title: c.title, origin: c.board_title,
      due: dayOf(c.due), path: c.path, id: c.card_id, laneId: c.lane_id,
    })),
    ...collapseSeries(events, today).filter((e) => e.path).map((e): PendingItem => ({
      key: `e:${e.path}:${e.id}:${e.occurrence_start ?? ""}`, kind: "event", title: e.title,
      origin: e.calendar_title ?? "", due: dayOf(e.occurrence_start ?? e.start), path: e.path as string,
      id: e.id, occurrence: e.occurrence_start,
    })),
  ];
  return rows
    .map((r, i) => ({ r, i }))
    .sort((a, b) => {
      if (a.r.due === b.r.due) return a.i - b.i;
      if (a.r.due === null) return 1;
      if (b.r.due === null) return -1;
      return a.r.due < b.r.due ? -1 : 1;
    })
    .map((x) => x.r);
}

export const isOverdue = (due: string | null, today: string): boolean => !!due && due < today;

/** First `n` rows plus how many were left out (for "see all (+k)"). */
export function limitRows<T>(rows: T[], n: number): { shown: T[]; hidden: number } {
  return { shown: rows.slice(0, n), hidden: Math.max(0, rows.length - n) };
}

type BoardLike = {
  path: string; title: string;
  stats?: { total: number; done: number; overdue: number; lanes: { id?: string; title: string; count: number; color?: string | null; done?: boolean }[] };
};

export type BoardRow = {
  path: string; title: string; total: number; done: number; overdue: number; pct: number;
  lanes: { id?: string; title: string; count: number; color?: string | null; done: boolean }[];
};

/** Boards with at least one card, busiest first; `pct` is the completed share (0-100). */
export function boardRows(boards: BoardLike[]): BoardRow[] {
  return boards
    .filter((b) => b.stats && b.stats.total > 0)
    .map((b): BoardRow => {
      const st = b.stats!;
      return {
        path: b.path, title: b.title, total: st.total, done: st.done, overdue: st.overdue,
        pct: Math.round((st.done / st.total) * 100),
        lanes: st.lanes.map((l) => ({ ...l, done: !!l.done })),
      };
    })
    .sort((a, b) => b.total - a.total || a.title.localeCompare(b.title));
}

export type Kpis = { pending: number; overdue: number; boardsOverdue: number; cards: number; events: number; completedCards: number; totalCards: number };

/** Headline numbers: what is on my plate, what is late, and how the boards I can see are doing. */
export function overviewKpis(pending: PendingItem[], boards: BoardRow[], today: string): Kpis {
  return {
    pending: pending.length,
    overdue: pending.filter((p) => isOverdue(p.due, today)).length,
    cards: pending.filter((p) => p.kind === "card").length,
    events: pending.filter((p) => p.kind === "event").length,
    boardsOverdue: boards.reduce((n, b) => n + b.overdue, 0),
    completedCards: boards.reduce((n, b) => n + b.done, 0),
    totalCards: boards.reduce((n, b) => n + b.total, 0),
  };
}

// --- folder history ----------------------------------------------------------------

export type AuditEntry = {
  id: number; ts: string; action: string; actor: string;
  subject_type: string; subject: string; role: string;
};

const AUDIT_KEYS: Record<string, "create" | "grant" | "revoke" | "asked" | "approved" | "denied" | "onAssign" | "onSkill" | "delete"> = {
  create: "create", grant: "grant", revoke: "revoke", access_requested: "asked",
  access_approved: "approved", access_denied: "denied", grant_on_assign: "onAssign",
  grant_on_skill_share: "onSkill", delete: "delete", delete_started: "delete",
};

/** i18n key suffix for an audit action. */
export const auditKey = (action: string) => AUDIT_KEYS[action] ?? "other";

// --- news (bell and desktop notices) -------------------------------------------------

/** One bell line coming from Collaboration. */
export type News = {
  key: string; at: number; title: string; label: string;
  /** Inbox row id and, for a bot notice, the conversation it leads to. */
  id?: number; sessionId?: string; notice?: boolean;
};

// --- bot notices (messages, failures, questions, alarms raised by the worker) ------

export const NOTICE_KINDS = ["bot_message", "bot_failure", "hitl", "alarm"] as const;

export const isNotice = (i: InboxItem): boolean => (NOTICE_KINDS as readonly string[]).includes(i.kind);

export const noticeSession = (i: InboxItem): string => (isNotice(i) ? str(i.ref.session_id) : "");

/** Unread messages and failures per bot id: the dot in the bot list. */
export function unreadByBot(items: InboxItem[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const i of items) {
    if (i.read_at || (i.kind !== "bot_message" && i.kind !== "bot_failure")) continue;
    const id = str((i.ref.bot as { id?: unknown } | undefined)?.id);
    if (id) out[id] = (out[id] ?? 0) + 1;
  }
  return out;
}

/** Unread rows that become lines in the bell. Questions are left out: the bell lists them already. */
export const bellItems = (items: InboxItem[]): InboxItem[] => items.filter((i) => !i.read_at && i.kind !== "hitl");

/** Label key of a bell line. */
export function newsKey(kind: string): "botMessage" | "botFailure" | "alarm" | "other" {
  if (kind === "bot_message") return "botMessage";
  if (kind === "bot_failure") return "botFailure";
  return kind === "alarm" ? "alarm" : "other";
}

/** The inbox page plus the unread notices that fell outside it, newest first, without repeats. */
export function mergeInbox(page: InboxItem[], notices: InboxItem[]): InboxItem[] {
  const seen = new Set(page.map((i) => i.id));
  return [...page, ...notices.filter((i) => !seen.has(i.id))].sort((a, b) => b.id - a.id);
}

/** Unread items newer than the last one already announced. */
export const freshItems = (items: InboxItem[], lastId: number): InboxItem[] =>
  items.filter((i) => i.id > lastId && !i.read_at);

export type DueSeen = { day: string; at: Record<string, number> };
export type Reminder = { key: string; title: string; late: boolean; at: number };

/** Due today or overdue; ``fresh`` holds what was not yet announced today. */
export function dueReminders(
  pending: PendingItem[], today: string, seen: DueSeen, now: number,
): { all: Reminder[]; fresh: Reminder[]; seen: DueSeen } {
  const before = seen.day === today ? seen.at : {};
  const at: Record<string, number> = {};
  const all: Reminder[] = [];
  const fresh: Reminder[] = [];
  for (const p of pending) {
    if (!p.due || p.due > today) continue;
    const key = `${p.kind}:${p.path}:${p.id}`;
    at[key] = before[key] ?? now;
    const r = { key: `d:${key}`, title: p.title, late: isOverdue(p.due, today), at: at[key] };
    all.push(r);
    if (before[key] === undefined) fresh.push(r);
  }
  return { all, fresh, seen: { day: today, at } };
}

// --- team view ---------------------------------------------------------------------

export type TeamCard = { path: string; id: string; title: string; board: string; due: string | null; late: boolean };
/** ``who`` is the assignee as written on the card; "" = nobody. */
export type TeamRow = { who: string; open: TeamCard[]; done: TeamCard[]; overdue: number };

type TeamHit = CardHitLike & { assignees?: string[]; completed_by?: string | null };

/** Open cards count for every assignee; a finished one for whoever finished it. */
export function teamRows(open: TeamHit[], done: TeamHit[], today: string): TeamRow[] {
  const rows = new Map<string, TeamRow>();
  const row = (who: string) => {
    const k = who.toLowerCase();
    let r = rows.get(k);
    if (!r) rows.set(k, (r = { who, open: [], done: [], overdue: 0 }));
    return r;
  };
  const card = (c: TeamHit, late: boolean): TeamCard =>
    ({ path: c.path, id: c.card_id, title: c.title, board: c.board_title, due: dayOf(c.due), late });
  for (const c of open) {
    const late = isOverdue(dayOf(c.due), today);
    for (const who of c.assignees?.length ? c.assignees : [""]) {
      const r = row(who);
      r.open.push(card(c, late));
      if (late) r.overdue += 1;
    }
  }
  for (const c of done) {
    const by = c.completed_by ? [c.completed_by] : c.assignees?.length ? c.assignees : [""];
    for (const who of by) row(who).done.push(card(c, false));
  }
  return [...rows.values()].sort((a, b) =>
    Number(!a.who) - Number(!b.who) || b.overdue - a.overdue || b.open.length - a.open.length || a.who.localeCompare(b.who));
}

export type TeamSort = "who" | "open" | "overdue" | "done";

/** Numbers sort biggest first and names A-Z; ``reverse`` flips it. Ties fall back to the name. */
export function sortTeam(rows: TeamRow[], by: TeamSort, reverse = false): TeamRow[] {
  const value = (r: TeamRow) => (by === "open" ? r.open.length : by === "done" ? r.done.length : r.overdue);
  return [...rows].sort((a, b) => {
    const d = by === "who" ? a.who.localeCompare(b.who) : value(b) - value(a);
    return (reverse ? -d : d) || a.who.localeCompare(b.who);
  });
}

export type BotRun = { id: string; title: string; updated_at: number; bot: string };
export type RunGroup = { key: string; bot: string; title: string; runs: BotRun[] };

/** Runs of one bot with the same title are one row (newest first, and the groups by their newest run). */
export function groupRuns(runs: BotRun[]): RunGroup[] {
  const groups = new Map<string, RunGroup>();
  for (const r of [...runs].sort((a, b) => b.updated_at - a.updated_at)) {
    const key = `${r.bot}\u0000${r.title}`;
    const g = groups.get(key);
    if (g) g.runs.push(r);
    else groups.set(key, { key, bot: r.bot, title: r.title, runs: [r] });
  }
  return [...groups.values()];
}
