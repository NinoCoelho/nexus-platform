// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import {
  canOffboard, canToggleStatus, recipientCandidates, confirmEmailMatches, reasonValid,
  parseAuditDetail, auditLabel, auditQuery,
} from "./adminModel.ts";

test("canOffboard only for disabled non-master", () => {
  assert.equal(canOffboard({ role: "user", status: "disabled" }), true);
  assert.equal(canOffboard({ role: "user", status: "active" }), false);
  assert.equal(canOffboard({ role: "user", status: "offboarded" }), false);
  assert.equal(canOffboard({ role: "master", status: "disabled" }), false);
});

test("offboarded accounts cannot be re-enabled or toggled", () => {
  assert.equal(canToggleStatus({ role: "user", status: "offboarded" }), false);
  assert.equal(canToggleStatus({ role: "user", status: "disabled" }), true);
  assert.equal(canToggleStatus({ role: "master", status: "active" }), false);
});

test("recipientCandidates: active, not source, no active grant yet", () => {
  const users = [
    { id: "s", email: "s@x", role: "user", status: "offboarded" },
    { id: "b", email: "b@x", role: "user", status: "active" },
    { id: "a", email: "a@x", role: "user", status: "active" },
    { id: "c", email: "c@x", role: "user", status: "active" },
    { id: "d", email: "d@x", role: "user", status: "disabled" },
  ];
  const grants = [
    { id: "1", recipient_user_id: "a", revoked_at: null },
    { id: "2", recipient_user_id: "c", revoked_at: "2026-01-01" },
  ];
  assert.deepEqual(recipientCandidates(users, "s", grants).map((u) => u.id), ["b", "c"]);
});

test("confirmEmailMatches is trimmed and case-insensitive; empty never matches", () => {
  assert.equal(confirmEmailMatches(" Ana@X.com ", "ana@x.com"), true);
  assert.equal(confirmEmailMatches("", ""), false);
  assert.equal(confirmEmailMatches("ana@x", "ana@x.com"), false);
});

test("reasonValid", () => {
  assert.equal(reasonValid("   "), false);
  assert.equal(reasonValid("left the company"), true);
  assert.equal(reasonValid("x".repeat(2001)), false);
});

test("audit helpers", () => {
  assert.deepEqual(parseAuditDetail({ detail_json: "not json" }), {});
  assert.deepEqual(parseAuditDetail({ detail_json: "[1]" }), {});
  const row = { target_user: "gone-1234567", recipient: "r1", detail_json: JSON.stringify({ email: "old@x.com" }) };
  assert.equal(auditLabel("gone-1234567", [], row), "old@x.com");
  assert.equal(auditLabel("r1", [{ id: "r1", email: "r@x.com" }], row), "r@x.com");
  assert.equal(auditLabel("zzzzzzzzzz", [], row), "zzzzzzzz");
  assert.equal(auditLabel("", [], row), "—");
  const quiet = "action=offboard%2Chandover_grant%2Chandover_revoke%2Chandover_import%2Cuser_delete_started%2Cuser_delete%2Cuser_delete_failed";
  assert.equal(auditQuery("u1", 50), `limit=50&user_id=u1&${quiet}`);
  assert.equal(auditQuery("", 50), `limit=50&${quiet}`);
  assert.equal(auditQuery("", 50, { showBrowse: true }), "limit=50");
  assert.equal(auditQuery("", 50, { showBrowse: true, beforeId: 9 }), "limit=50&before_id=9");
});
