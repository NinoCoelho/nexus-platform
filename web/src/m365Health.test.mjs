// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { connectionNotice, editorNotices, findTrigger, triggerNotices } from "./m365Health.ts";

const base = { enabled: true, allowed: true, connected: true, triggers: [] };
const NOW = Date.parse("2026-01-10T00:00:00Z");

test("connection problems come first and point to Settings when the user can fix them", () => {
  assert.equal(connectionNotice(base), null);
  assert.deepEqual(connectionNotice({ ...base, connected: false }), { key: "notConnected", settings: true });
  assert.deepEqual(connectionNotice({ ...base, connected: false, expired_at: "x" }), { key: "expired", at: "x", settings: true });
  assert.deepEqual(connectionNotice({ ...base, enabled: false, connected: false }), { key: "off" });
});

test("a trigger is matched by what it watches", () => {
  const st = { ...base, triggers: [
    { event: "file.changed", drive_id: "A" }, { event: "file.changed", drive_id: "B", error: "not_found", error_at: "t" },
    { event: "teams.message", chat_id: "C" }, { event: "mail.received" }] };
  assert.equal(findTrigger(st, { event: "file.changed", drive_id: "B", folder: "x" }).error, "not_found");
  assert.equal(findTrigger(st, { event: "file.changed", drive_id: "Z" }), undefined);
  assert.equal(findTrigger(st, { event: "teams.message", chat_id: "C", team_id: "T" }).chat_id, "C");
  assert.deepEqual(editorNotices(st, { event: "file.changed", drive_id: "B" }), [{ key: "not_found", at: "t", settings: false }]);
  assert.deepEqual(editorNotices(st, { event: "mail.received" }), []);
  assert.deepEqual(editorNotices({ ...st, triggers_rejected: true }, { event: "mail.received" }), [{ key: "rejected" }]);
});

test("a gap is shown for a week", () => {
  assert.deepEqual(triggerNotices({ event: "x", gap_at: "2026-01-08T00:00:00Z" }, NOW), [{ key: "gap", at: "2026-01-08T00:00:00Z" }]);
  assert.deepEqual(triggerNotices({ event: "x", gap_at: "2026-01-01T00:00:00Z" }, NOW), []);
});
