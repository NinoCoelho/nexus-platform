// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import {
  roleRank, canWrite, canManage, inboxKindKey, inboxTarget, unreadCount, pendingAccess,
  subjectLabel, validFolderName, sharedPath, granteeName, initials, relativeTime, shareableSkills,
  sharedWithSummary, pendingFirst,
  pendingItems, isOverdue, limitRows, boardRows, overviewKpis, dayOf, groupByDay, activityQuery, auditKey, freshItems, dueReminders, teamRows, sortTeam, groupRuns,
  unreadByBot, bellItems, newsKey, noticeSession, mergeInbox,
} from "./model.ts";

test("role ranks and capabilities", () => {
  assert.ok(roleRank("manager") > roleRank("editor") && roleRank("editor") > roleRank("reader"));
  assert.equal(roleRank("root"), 0);
  assert.equal(roleRank(null), 0);
  assert.deepEqual([canWrite("reader"), canWrite("editor"), canWrite("manager")], [false, true, true]);
  assert.deepEqual([canManage("editor"), canManage("manager"), canManage(undefined)], [false, true, false]);
});

test("inbox kinds map to labels; unknown falls back", () => {
  assert.equal(inboxKindKey("shared_access_request"), "request");
  assert.equal(inboxKindKey("assignment"), "assignment");
  assert.equal(inboxKindKey("whatever"), "other");
});

test("inbox targets: requests are decided inline, skills tab, vault path for assignments", () => {
  const base = { id: 1, title: "", body: "", created_at: "", read_at: null };
  assert.deepEqual(inboxTarget({ ...base, kind: "shared_access_request", ref: {} }), { tab: "none" });
  assert.deepEqual(inboxTarget({ ...base, kind: "shared_access_decision", ref: {} }), { tab: "folders" });
  assert.deepEqual(inboxTarget({ ...base, kind: "skill_shared", ref: {} }), { tab: "skills" });
  assert.deepEqual(
    inboxTarget({ ...base, kind: "assignment", ref: { path: "Shared/Status Report/board.md" } }),
    { tab: "none", vaultPath: "Shared/Status Report/board.md" });
  assert.deepEqual(inboxTarget({ ...base, kind: "assignment", ref: { path: 7 } }), { tab: "none" });
});

test("unread count ignores read items", () => {
  const mk = (read_at) => ({ id: 1, kind: "x", title: "", body: "", created_at: "", read_at, ref: {} });
  assert.equal(unreadCount([mk(null), mk("2026-01-01"), mk(null)]), 2);
});

test("pending access hides granted rows", () => {
  const rows = [{ folder: "A", role_needed: "editor", status: "granted", users: [] },
    { folder: "B", role_needed: "editor", status: "needs_grant", users: ["x"] }];
  assert.deepEqual(pendingAccess(rows).map((r) => r.folder), ["B"]);
});

test("subject labels use names, '*' is everyone", () => {
  assert.equal(subjectLabel({ subject_type: "*", subject_id: "*" }, {}), "*");
  assert.equal(subjectLabel({ subject_type: "group", subject_id: "ops" }, { "group:ops": "Ops" }), "Ops");
  assert.equal(subjectLabel({ subject_type: "user", subject_id: "u1" }, {}), "u1");
});

test("folder name validation mirrors the gateway", () => {
  for (const ok of ["Status Report", "q4-2026", "Controladoria.v2"]) assert.equal(validFolderName(ok), true, ok);
  for (const bad of ["", "../x", "a/b", ".hidden", "x".repeat(70), "end."]) assert.equal(validFolderName(bad), false, bad);
  assert.equal(sharedPath("Status Report"), "Shared/Status Report");
});

test("grantee names prefer the server label and never a raw id when a label exists", () => {
  assert.equal(granteeName({ subject_type: "user", subject_id: "abc123", label: "ana@x.com" }, "Everyone"), "ana@x.com");
  assert.equal(granteeName({ subject_type: "*", subject_id: "*", label: "" }, "Everyone"), "Everyone");
  assert.equal(granteeName({ subject_type: "group", subject_id: "ops" }, "Everyone"), "ops");
});

test("initials", () => {
  assert.equal(initials("ana.silva@x.com"), "AS");
  assert.equal(initials("controladoria"), "CO");
  assert.equal(initials(""), "?");
});

test("relative time buckets, SQLite-style timestamps are UTC", () => {
  const now = Date.parse("2026-12-20T12:00:00Z");
  assert.deepEqual(relativeTime("2026-12-20T11:59:40Z", now), { key: "now", n: 0 });
  assert.deepEqual(relativeTime("2026-12-20T11:30:00", now), { key: "min", n: 30 });
  assert.deepEqual(relativeTime("2026-12-20T07:00:00+00:00", now), { key: "hour", n: 5 });
  assert.deepEqual(relativeTime("2026-12-18T12:00:00Z", now), { key: "day", n: 2 });
  assert.equal(relativeTime("2026-11-01T00:00:00Z", now).key, "date");
  assert.equal(relativeTime("garbage", now).key, "date");
});

test("shareable skills: own custom skills not already shared", () => {
  const all = [{ name: "a", trust: "user" }, { name: "b", trust: "builtin" }, { name: "c" }, { name: "d", trust: "shared" }, { name: "e", trust: "user" }, { name: "f", trust: "agent" }];
  assert.deepEqual(shareableSkills(all, [{ name: "e" }]), [{ name: "a" }, { name: "c" }, { name: "f" }]);
});

test("share summary and pending-first ordering", () => {
  assert.deepEqual(sharedWithSummary(["a", "b", "c", "d", "e"]), { shown: ["a", "b", "c"], more: 2 });
  assert.deepEqual(sharedWithSummary(["a"]), { shown: ["a"], more: 0 });
  assert.deepEqual(pendingFirst([{ status: "approved" }, { status: "pending" }]).map((r) => r.status), ["pending", "approved"]);
});

test("pending items merge cards and events, soonest first, undated last", () => {
  const items = pendingItems(
    [{ path: "b.md", board_title: "B", lane_id: "todo", card_id: "1", title: "late", due: "2026-01-02" },
     { path: "b.md", board_title: "B", lane_id: "todo", card_id: "2", title: "none", due: null }],
    [{ path: "c.md", calendar_title: "Cal", id: "e", title: "ev", start: "2026-01-01T09:00:00Z", occurrence_start: "2026-01-01T09:00:00Z" },
     { id: "x", title: "no path", start: "2026-01-01" }],
  );
  assert.deepEqual(items.map((i) => i.title), ["ev", "late", "none"]);
  assert.equal(items[0].kind, "event");
  assert.equal(items[0].occurrence, "2026-01-01T09:00:00Z");
  assert.equal(dayOf("bad"), null);
});

test("overdue, limits, board rows and kpis", () => {
  assert.equal(isOverdue("2026-01-01", "2026-01-02"), true);
  assert.equal(isOverdue("2026-01-02", "2026-01-02"), false);
  assert.equal(isOverdue(null, "2026-01-02"), false);
  assert.deepEqual(limitRows([1, 2, 3], 2), { shown: [1, 2], hidden: 1 });
  assert.deepEqual(limitRows([1], 5), { shown: [1], hidden: 0 });
  const rows = boardRows([
    { path: "a.md", title: "A", stats: { total: 4, done: 1, overdue: 1, lanes: [{ title: "Todo", count: 3 }, { title: "Done", count: 1, done: true }] } },
    { path: "e.md", title: "Empty", stats: { total: 0, done: 0, overdue: 0, lanes: [] } },
    { path: "n.md", title: "NoStats" },
  ]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].pct, 25);
  assert.equal(rows[0].lanes[1].done, true);
  const pending = pendingItems([{ path: "a.md", board_title: "A", lane_id: "t", card_id: "1", title: "x", due: "2026-01-01" }], []);
  assert.deepEqual(overviewKpis(pending, rows, "2026-01-05"),
    { boardsOverdue: rows.reduce((n, b) => n + b.overdue, 0), pending: 1, overdue: 1, cards: 1, events: 0, completedCards: 1, totalCards: 4 });
});

test("completion notices are activity and open the item", () => {
  assert.equal(inboxKindKey("completion"), "completion");
  const it = { id: 1, kind: "completion", title: "t", body: "", created_at: "", read_at: null, ref: { path: "Shared/x/b.md" } };
  assert.deepEqual(inboxTarget(it), { tab: "none", vaultPath: "Shared/x/b.md" });
});

test("a recurring series is listed once, at its next occurrence from today", () => {
  const occ = (d) => ({ path: "c.md", calendar_title: "C", id: "s", title: "Standup", start: "2026-01-01T10:00:00Z", occurrence_start: `${d}T10:00:00Z`, rrule: "FREQ=DAILY" });
  const items = pendingItems([], [occ("2026-01-03"), occ("2026-01-06"), occ("2026-01-05"), occ("2026-01-04")], "2026-01-05");
  assert.equal(items.length, 1);
  assert.equal(items[0].due, "2026-01-05");
  assert.equal(items[0].occurrence, "2026-01-05T10:00:00Z");
  // only past occurrences of a series: nothing to do; a one-off past event stays (it is late)
  assert.equal(pendingItems([], [occ("2026-01-02")], "2026-01-05").length, 0);
  const once = { path: "c.md", id: "o", title: "Once", start: "2026-01-02T10:00:00Z", occurrence_start: "2026-01-02T10:00:00Z" };
  assert.equal(pendingItems([], [once], "2026-01-05").length, 1);
});

test("card notices open the card; decisions open the folder unless denied", () => {
  const base = { id: 1, title: "", body: "", created_at: "", read_at: null };
  const ref = { path: "Shared/x/b.md", item_id: "c1", item_kind: "kanban_card" };
  assert.deepEqual(inboxTarget({ ...base, kind: "assignment", ref }), { tab: "none", card: { path: "Shared/x/b.md", id: "c1" } });
  assert.deepEqual(inboxTarget({ ...base, kind: "assignment", ref: { ...ref, item_kind: "calendar_event" } }),
    { tab: "none", vaultPath: "Shared/x/b.md" });
  const d = (status) => inboxTarget({ ...base, kind: "shared_access_decision", ref: { folder_id: "f1", status } });
  assert.deepEqual(d("approved"), { tab: "folders", folderId: "f1" });
  assert.deepEqual(d("denied"), { tab: "folders" });
});

test("activity pages leave requests out and carry the cursor", () => {
  const all = new URLSearchParams(activityQuery("all", "  ", 30));
  assert.ok(!all.get("kind").includes("request"));
  assert.equal(all.get("q"), null);
  const next = new URLSearchParams(activityQuery("decision", "a&b", 30, 9));
  assert.equal(next.get("kind"), "shared_access_decision");
  assert.equal(next.get("q"), "a&b");
  assert.equal(next.get("before_id"), "9");
});

test("rows are grouped by local day", () => {
  const now = new Date(2026, 11, 24, 15, 0);
  const mk = (id, d) => ({ id, kind: "x", title: "", body: "", read_at: null, ref: {}, created_at: d.toISOString() });
  const g = groupByDay([mk(3, new Date(2026, 11, 24, 9)), mk(2, new Date(2026, 11, 24, 1)),
    mk(1, new Date(2026, 11, 23, 23)), mk(0, new Date(2026, 11, 1, 12))], now);
  assert.deepEqual(g.map((x) => [x.label, x.items.length]), [["today", 2], ["yesterday", 1], ["date", 1]]);
});

test("every recorded folder action has a sentence", () => {
  for (const a of ["create", "grant", "revoke", "access_requested", "access_approved", "access_denied",
    "grant_on_assign", "grant_on_skill_share", "delete", "delete_started"]) assert.notEqual(auditKey(a), "other");
  assert.equal(auditKey("new_thing"), "other");
});

test("access and comment notices have their own targets", () => {
  const base = { id: 1, title: "", body: "", created_at: "", read_at: null };
  assert.equal(inboxKindKey("comment"), "comment");
  assert.deepEqual(inboxTarget({ ...base, kind: "shared_access_change", ref: { folder_id: "f", change: "granted" } }), { tab: "folders", folderId: "f" });
  assert.deepEqual(inboxTarget({ ...base, kind: "shared_access_change", ref: { folder_id: "f", change: "removed" } }), { tab: "folders" });
  assert.deepEqual(inboxTarget({ ...base, kind: "comment", ref: { path: "p", item_id: "c", item_kind: "kanban_card" } }),
    { tab: "none", card: { path: "p", id: "c" } });
});

test("only newer unread items are announced", () => {
  const mk = (id, read_at = null) => ({ id, kind: "x", title: "", body: "", created_at: "", read_at, ref: {} });
  assert.deepEqual(freshItems([mk(5), mk(4, "r"), mk(3)], 3).map((i) => i.id), [5]);
});

test("a due item is announced once a day", () => {
  const item = (id, due) => ({ key: id, kind: "card", title: id, origin: "", due, path: "p", id });
  const rows = [item("late", "2026-12-20"), item("now", "2026-12-24"), item("later", "2026-12-30"), item("none", null)];
  const first = dueReminders(rows, "2026-12-24", { day: "", at: {} }, 100);
  assert.deepEqual(first.fresh.map((r) => [r.title, r.late]), [["late", true], ["now", false]]);
  const again = dueReminders(rows, "2026-12-24", first.seen, 200);
  assert.equal(again.fresh.length, 0);
  assert.equal(again.all[0].at, 100);
  assert.equal(dueReminders(rows, "2026-12-25", first.seen, 300).fresh.length, 2);
});

test("team rows: load per assignee, done by who finished, unassigned last", () => {
  const c = (card_id, extra) => ({ path: "p", board_title: "B", lane_id: "l", card_id, title: card_id, ...extra });
  const rows = teamRows(
    [c("1", { assignees: ["ana@x.com", "bia@x.com"], due: "2026-12-01" }), c("2", { assignees: [] }), c("3", { assignees: ["Ana@x.com"] })],
    [c("4", { assignees: ["ana@x.com"], completed_by: "bia@x.com" })], "2026-12-24");
  assert.deepEqual(rows.map((r) => [r.who, r.open.length, r.overdue, r.done.length]),
    [["ana@x.com", 2, 1, 0], ["bia@x.com", 1, 1, 1], ["", 1, 0, 0]]);
});

test("bot notices: bell lines, per-bot unread and the chat they lead to", () => {
  const item = (id, kind, ref = {}, read_at = null) => ({ id, kind, ref, read_at, title: "", body: "", created_at: "" });
  const items = [
    item(5, "bot_message", { session_id: "s1", bot: { id: "main" } }),
    item(4, "bot_failure", { session_id: "s2", bot: { id: "p1" } }),
    item(3, "hitl", { session_id: "s3", bot: { id: "p1" } }),
    item(2, "alarm"),
    item(1, "bot_message", { session_id: "s1", bot: { id: "main" } }, "2026-01-01"),
    item(0, "comment", { session_id: "x" }),
  ];
  assert.deepEqual(unreadByBot(items), { main: 1, p1: 1 });
  assert.deepEqual(bellItems(items).map((i) => i.id), [5, 4, 2, 0]);
  assert.deepEqual(["bot_message", "bot_failure", "alarm"].map(newsKey), ["botMessage", "botFailure", "alarm"]);
  assert.equal(noticeSession(items[0]), "s1");
  assert.equal(noticeSession(items[5]), "");
  assert.deepEqual(mergeInbox([item(5, "bot_message")], [item(7, "alarm"), item(5, "bot_message")]).map((i) => i.id), [7, 5]);
});

test("team sorting and run grouping", () => {
  const row = (who, open, overdue) => ({ who, open: Array(open).fill({}), done: [], overdue });
  const rows = [row("b", 1, 2), row("a", 3, 0), row("c", 3, 0)];
  assert.deepEqual(sortTeam(rows, "overdue").map((r) => r.who), ["b", "a", "c"]);
  assert.deepEqual(sortTeam(rows, "open").map((r) => r.who), ["a", "c", "b"]);
  assert.deepEqual(sortTeam(rows, "who", true).map((r) => r.who), ["c", "b", "a"]);
  const run = (id, title, updated_at, bot = "x") => ({ id, title, updated_at, bot });
  const groups = groupRuns([run("1", "mail", 1), run("2", "file", 2), run("3", "mail", 3), run("4", "mail", 0, "y")]);
  assert.deepEqual(groups.map((g) => [g.bot, g.title, g.runs.map((r) => r.id)]), [["x", "mail", ["3", "1"]], ["x", "file", ["2"]], ["y", "mail", ["4"]]]);
});
