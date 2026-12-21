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
  const all = [{ name: "a", trust: "user" }, { name: "b", trust: "builtin" }, { name: "c" }, { name: "d", trust: "shared" }, { name: "e", trust: "user" }];
  assert.deepEqual(shareableSkills(all, [{ name: "e" }]), [{ name: "a" }, { name: "c" }]);
});

test("share summary and pending-first ordering", () => {
  assert.deepEqual(sharedWithSummary(["a", "b", "c", "d", "e"]), { shown: ["a", "b", "c"], more: 2 });
  assert.deepEqual(sharedWithSummary(["a"]), { shown: ["a"], more: 0 });
  assert.deepEqual(pendingFirst([{ status: "approved" }, { status: "pending" }]).map((r) => r.status), ["pending", "approved"]);
});
