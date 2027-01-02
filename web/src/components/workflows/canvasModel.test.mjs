// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as m from "./canvasModel.ts";

const base = () => ({
  id: "w",
  triggers: [{ type: "manual" }],
  stages: [
    { id: "a", type: "tool", tool: "echo" },
    { id: "b", type: "agent", goal: "x ${payload.outputs.a.result}", run_after: ["a"] },
    { id: "c", type: "tool", tool: "t", run_after: ["b"], run_if: "payload.outputs.b.choice == 'x'" },
  ],
});

test("layout puts dependents in later layers and survives cycles / unknown refs", () => {
  const l = m.layout(base().stages);
  assert.deepEqual([l.pos.a.layer, l.pos.b.layer, l.pos.c.layer], [0, 1, 2]);
  assert.ok(l.pos.b.x > l.pos.a.x && l.width > 0 && l.height > 0);
  const diamond = [{ id: "a", type: "tool" }, { id: "b", type: "tool", run_after: ["a"] }, { id: "c", type: "tool", run_after: ["a"] }, { id: "d", type: "tool", run_after: ["b", "c"] }];
  const ld = m.layout(diamond);
  assert.equal(ld.pos.b.layer, ld.pos.c.layer);
  assert.notEqual(ld.pos.b.y, ld.pos.c.y);
  assert.equal(ld.pos.d.layer, 2);
  const cyc = m.layout([{ id: "a", type: "tool", run_after: ["b"] }, { id: "b", type: "tool", run_after: ["a"] }, { id: "z", type: "tool", run_after: ["ghost"] }]);
  assert.ok(Object.keys(cyc.pos).length === 3);
});

test("addStage gives unique ids, defaults and an optional dependency; input is not mutated", () => {
  const d = base();
  const snap = JSON.stringify(d);
  const r1 = m.addStage(d, "tool", "c");
  assert.equal(JSON.stringify(d), snap);
  assert.equal(r1.id, "tool1");
  const s = m.stagesOf(r1.doc).find((x) => x.id === "tool1");
  assert.deepEqual(s.run_after, ["c"]);
  assert.equal(s.tool, "http_call");
  assert.equal(m.addStage(r1.doc, "tool").id, "tool2");
  assert.equal(m.addStage(d, "mcp_tool").id, "mcp_tool1");
  assert.ok(m.ID_RE.test(m.addStage(d, "mcp_tool").id));
  assert.equal(m.stagesOf(m.addStage(d, "gate", "nope").doc).at(-1).run_after, undefined);
});

test("removeStage cleans dependencies and drops empty run_after", () => {
  const r = m.removeStage(base(), "b");
  assert.deepEqual(m.stagesOf(r).map((s) => s.id), ["a", "c"]);
  assert.equal(m.stagesOf(r)[1].run_after, undefined);
});

test("toggleDep adds, removes and refuses cycles", () => {
  const d = base();
  const added = m.toggleDep(d, "a", "c");
  assert.deepEqual(m.stagesOf(added)[2].run_after, ["b", "a"]);
  const removed = m.toggleDep(added, "a", "c");
  assert.deepEqual(m.stagesOf(removed)[2].run_after, ["b"]);
  assert.equal(m.toggleDep(d, "c", "a"), null); // a -> ... -> c, so c before a is a cycle
  assert.equal(m.toggleDep(d, "a", "a"), null);
  assert.equal(m.toggleDep(d, "ghost", "a"), null);
  assert.equal(m.wouldCycle(m.stagesOf(d), "c", "b"), true);
  assert.equal(m.wouldCycle(m.stagesOf(d), "a", "c"), false);
});

test("renameStage rewrites run_after and outputs.<id> references, rejects bad or taken ids", () => {
  const r = m.renameStage(base(), "b", "triage");
  const [a, t, c] = m.stagesOf(r);
  assert.equal(t.id, "triage");
  assert.deepEqual(c.run_after, ["triage"]);
  assert.equal(c.run_if, "payload.outputs.triage.choice == 'x'");
  assert.equal(a.tool, "echo");
  const r2 = m.renameStage(base(), "a", "first");
  assert.equal(m.stagesOf(r2)[1].goal, "x ${payload.outputs.first.result}");
  // prefix of another id is not touched: renaming "a" must not break "outputs.ab"
  const tricky = { stages: [{ id: "a", type: "tool" }, { id: "ab", type: "tool" }, { id: "z", type: "agent", goal: "${payload.outputs.ab.x} ${payload.outputs.a.x}", run_after: ["a", "ab"] }] };
  assert.equal(m.stagesOf(m.renameStage(tricky, "a", "q"))[2].goal, "${payload.outputs.ab.x} ${payload.outputs.q.x}");
  assert.equal(m.renameStage(base(), "a", "b"), null);
  assert.equal(m.renameStage(base(), "a", "Bad Id"), null);
  assert.equal(m.renameStage(base(), "ghost", "x"), null);
});

test("setStageField removes empty values; setStageType swaps type-specific fields", () => {
  const d = m.setStageField(base(), "a", "tool", "");
  assert.equal("tool" in m.stagesOf(d)[0], false);
  const e = m.setStageField(base(), "b", "choose", ["x", "y"]);
  assert.deepEqual(m.stagesOf(e)[1].choose, ["x", "y"]);
  assert.equal("choose" in m.stagesOf(m.setStageField(e, "b", "choose", []))[1], false);
  const g = m.setStageType(base(), "a", "gate");
  const s = m.stagesOf(g)[0];
  assert.equal(s.type, "gate");
  assert.equal("tool" in s, false);
  assert.equal(s.prompt, "Approve?");
  assert.equal(s.id, "a");
});

test("setRetry only writes meaningful values", () => {
  const r = m.setRetry(base(), "a", 3, 5);
  assert.deepEqual(m.stagesOf(r)[0].retry, { max_attempts: 3, backoff_s: 5 });
  assert.equal("retry" in m.stagesOf(m.setRetry(r, "a", 1, 0))[0], false);
});

test("unknown fields and triggers survive every edit", () => {
  const d = base();
  d.stages[0].rollback = { tool: "undo" };
  d.stages[0].custom = { keep: true };
  let x = m.addStage(d, "wait").doc;
  x = m.renameStage(x, "a", "first");
  x = m.toggleDep(x, "first", "c");
  assert.deepEqual(m.stagesOf(x)[0].rollback, { tool: "undo" });
  assert.deepEqual(m.stagesOf(x)[0].custom, { keep: true });
  assert.deepEqual(x.triggers, [{ type: "manual" }]);
});

test("connections: remove one, move one atomically", () => {
  const doc = { stages: [{ id: "a", type: "tool" }, { id: "b", type: "tool", run_after: ["a"] }, { id: "c", type: "tool", run_after: ["b"] }, { id: "d", type: "tool" }] };
  const deps = (d, id) => d.stages.find((s) => s.id === id).run_after;
  assert.equal(deps(m.removeDep(doc, "a", "b"), "b"), undefined);
  assert.equal(m.removeDep(doc, "a", "d"), doc);
  const moved = m.moveDep(doc, { from: "a", to: "b" }, { from: "a", to: "d" });
  assert.equal(deps(moved, "b"), undefined);
  assert.deepEqual(deps(moved, "d"), ["a"]);
  assert.equal(m.moveDep(doc, { from: "a", to: "b" }, { from: "c", to: "b" }), null); // cycle
  assert.equal(m.moveDep(doc, { from: "a", to: "b" }, { from: "b", to: "c" }), doc); // already linked
  assert.equal(m.moveDep(doc, { from: "a", to: "b" }, { from: "@trigger:0", to: "b" }), doc);
});

test("error handlers: link, scope, unlink, move, rename and remove", () => {
  const doc = { stages: [{ id: "a", type: "tool" }, { id: "b", type: "tool", run_after: ["a"] }, { id: "h", type: "agent" }, { id: "g", type: "gate" }] };
  const h = (d) => d.stages.find((s) => s.id === "h");
  const one = m.linkError(doc, "a", "h");
  assert.deepEqual(h(one).on_error, ["a"]);
  const scope = m.linkError(one, "b", "h");
  assert.deepEqual(h(scope).on_error, ["a", "b"]);
  assert.deepEqual([...m.errorBranch(scope.stages)], ["h"]);
  assert.equal(m.linkError(doc, "a", "b"), "deps");
  assert.equal(m.linkError(doc, "a", "g"), "gate");
  assert.equal(m.linkError(one, "h", "g"), "branch");
  assert.equal(m.linkError(one, "a", "g"), "taken");
  assert.deepEqual(h(m.unlinkError(one, "a", "h")).on_error, []); // still a handler, the validator reports it
  assert.deepEqual(h(m.moveError(one, { from: "a", to: "h" }, { from: "b", to: "h" })).on_error, ["b"]);
  assert.deepEqual(h(m.renameStage(scope, "a", "first")).on_error, ["first", "b"]);
  assert.deepEqual(h(m.removeStage(scope, "a")).on_error, ["b"]);
  assert.ok(m.layout(scope.stages).pos.h.layer > m.layout(scope.stages).pos.b.layer);
  assert.equal(h(m.setHandler(one, "h", undefined)).on_error, undefined);
});

test("error handlers: removing one releases its branch", () => {
  const stages = [{ id: "a", type: "tool" }, { id: "h", type: "tool", on_error: ["a"] }, { id: "mail", type: "tool", run_after: ["h"] }];
  assert.deepEqual(m.releasedSteps(stages, m.removeStage({ stages }, "h").stages), ["mail"]);
  assert.deepEqual(m.releasedSteps(stages, m.setHandler({ stages }, "h", undefined).stages), ["h", "mail"]);
  assert.deepEqual(m.releasedSteps(stages, m.removeStage({ stages }, "mail").stages), []);
});
