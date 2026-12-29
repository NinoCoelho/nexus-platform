// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { eventAuthor, eventText, writtenComments } from "./historyModel.ts";

const dict = JSON.parse(readFileSync(new URL("../../i18n/en/kanban.json", import.meta.url), "utf8"));
const t = (k, v = {}) => {
  assert.ok(k in dict, `missing key ${k}`);
  return dict[k].replace(/\{(\w+)\}/g, (_, n) => String(v[n]));
};
const label = (a) => a.split("@")[0];
const c = (event, author = "ana@x.co") => ({ id: "1", author, at: "", text: "stored", event });
const text = (event) => eventText(c(event), t, label);

test("each event kind has a sentence", () => {
  assert.equal(text({ type: "created", to: "Todo" }), "created the card in Todo");
  assert.equal(text({ type: "moved", from: "Todo", to: "Doing" }), "moved from Todo to Doing");
  assert.match(text({ type: "moved", from: "A", to: "B", completed: true }), /completed it$/);
  assert.match(text({ type: "moved", from: "A", to: "B", reopened: true }), /reopened it$/);
  assert.equal(text({ type: "priority", to: "high" }), "changed the priority: — → high");
  assert.equal(text({ type: "due", from: "2026-01-01" }), "changed the due date: 2026-01-01 → —");
  assert.equal(text({ type: "assignees", added: ["bia@x.co"], removed: ["ze@x.co"] }), "changed the assignees: + bia; − ze");
  assert.equal(text({ type: "labels", added: ["a", "b"] }), "changed the labels: + a, b");
  for (const type of ["title", "body", "completed", "reopened"]) assert.notEqual(text({ type }), "stored");
  assert.equal(text({ type: "status", to: "running" }), "started the run");
  assert.equal(text({ type: "status", to: "failed", error: "cancelled", retries: 2 }), "run failed. Stopped manually. Retries: 2.");
});

test("unknown kinds fall back to the stored text", () => {
  assert.equal(text({ type: "future" }), "stored");
  assert.equal(text({ type: "status", to: "future" }), "stored");
});

test("authors", () => {
  assert.equal(eventAuthor(c({ type: "body" }), t, label), "ana");
  assert.equal(eventAuthor(c({ type: "body", by: "ana@x.co" }, "agent"), t, label), "Agent (for ana)");
  assert.equal(eventAuthor(c({ type: "body" }, "agent"), t, label), "Agent");
  assert.equal(eventAuthor(c({ type: "body" }, "system"), t, label), "System");
});

test("written comments exclude the history", () => {
  assert.deepEqual(writtenComments({ comments: [c({ type: "body" }), { id: "2", author: "a", at: "", text: "oi" }] }).map((x) => x.id), ["2"]);
  assert.deepEqual(writtenComments({}), []);
});
