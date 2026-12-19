// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// historyToMessages (panel.js, extracted verbatim): with include_tools the rows
// carry `tool` results — they must never become bubbles, and the turn's latest
// `plan` result becomes ONE plan card on a bubble of that turn.
//   node chrome/tests/panel_history_plan.test.mjs chrome

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { parsePlanResult } from "../lib/plan.js";
import { splitContent } from "../lib/attachments.js";

const SRC = fs.readFileSync(path.join(process.argv[2] || ".", "panel.js"), "utf8");
function extract(name) {
  const at = SRC.indexOf("function " + name + "(");
  assert.ok(at >= 0, name);
  let i = SRC.indexOf("{", at), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === "{") depth++;
    else if (SRC[i] === "}" && --depth === 0) break;
  }
  return SRC.slice(at, i + 1);
}
const sandbox = {
  parsePlanResult,
  splitContent,
  TEAM_MARKER: "<!-- nx:team -->",
  CONTEXT_RE: /<context>[\s\S]*?<\/context>\s*/,
};
vm.createContext(sandbox);
vm.runInContext(extract("historyToMessages"), sandbox);
// vm-realm arrays fail deepStrictEqual's prototype check: normalize via JSON.
const history = (rows) => JSON.parse(JSON.stringify(sandbox.historyToMessages(rows)));

const plan = (status, steps = "open") => JSON.stringify({
  ok: true, path: "plans/p.md",
  plan: { title: "P", status, current_phase: 1, phases: [{ name: "A", gate: "user", steps: [{ id: "1.1", text: "s", status: steps }] }] },
});

test("tool rows are not bubbles; plan card lands on the turn's bubble", () => {
  const out = history([
    { role: "user", content: "<context>x</context>\nplan it" },
    { role: "assistant", content: "", tool_calls: [{ id: "c1", name: "plan" }] },
    { role: "tool", tool_call_id: "c1", content: plan("draft") },
    { role: "assistant", content: "Here is the plan." },
  ]);
  assert.deepEqual(out.map((m) => m.role), ["user", "assistant", "assistant"]);
  assert.equal(out[0].text, "plan it");
  assert.equal(out[1].plan.plan.status, "draft");
  assert.equal(out[1].text, "");
  assert.equal(out[2].plan, undefined);
});

test("a later plan result in the same turn updates the same card (final state wins)", () => {
  const out = history([
    { role: "user", content: "go" },
    { role: "assistant", content: "working", tool_calls: [{ id: "a", name: "plan" }] },
    { role: "tool", tool_call_id: "a", content: plan("executing") },
    { role: "assistant", content: "", tool_calls: [{ id: "b", name: "plan" }] },
    { role: "tool", tool_call_id: "b", content: plan("done", "done") },
  ]);
  assert.equal(out.length, 2);
  assert.equal(out[1].plan.plan.status, "done");
  assert.equal(out[1].text, "working");
});

test("each turn gets its own card; non-plan tools only become chips", () => {
  const out = history([
    { role: "user", content: "1" },
    { role: "assistant", content: "a", tool_calls: [{ id: "x", name: "plan" }, { id: "y", name: "vault_read" }] },
    { role: "tool", tool_call_id: "x", content: plan("draft") },
    { role: "tool", tool_call_id: "y", content: "text" },
    { role: "user", content: "2" },
    { role: "assistant", content: "b" },
  ]);
  assert.equal(out.length, 4);
  assert.deepEqual(out[1].tools, ["plan", "vault_read"]);
  assert.ok(out[1].plan);
  assert.equal(out[3].plan, undefined);
});

test("assistant rows with neither text nor plan stay dropped", () => {
  const out = history([
    { role: "user", content: "q" },
    { role: "assistant", content: "", tool_calls: [{ id: "z", name: "vault_read" }] },
    { role: "tool", tool_call_id: "z", content: "x" },
  ]);
  assert.deepEqual(out.map((m) => m.role), ["user"]);
});
