// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { parsePlanResult, latestPlan, planProgress } from "./planModel.ts";

const mk = (status, steps) => JSON.stringify({
  ok: true, path: "plans/a.md",
  plan: { title: "T", status, current_phase: 1, log: [],
    phases: [{ name: "P1", gate: "auto", exit_check: "ok", steps }] },
});

test("parsePlanResult reads the plan and normalizes fields", () => {
  const r = parsePlanResult(mk("draft", [{ id: "1.1", text: "a", status: "weird" }]));
  assert.equal(r.path, "plans/a.md");
  assert.equal(r.plan.phases[0].steps[0].status, "open");
  assert.equal(r.plan.phases[0].gate, "auto");
});

test("parsePlanResult rejeita erro, null e lixo", () => {
  assert.equal(parsePlanResult('{"ok":false,"error":"x"}'), null);
  assert.equal(parsePlanResult('{"ok":true,"plan":null}'), null);
  assert.equal(parsePlanResult("not json"), null);
  assert.equal(parsePlanResult(undefined), null);
});

test("latestPlan picks the last valid plan result", () => {
  const steps = [
    { name: "plan", result: mk("draft", [{ id: "1.1", text: "a", status: "open" }]) },
    { name: "bash", result: "x" },
    { name: "plan", result: mk("executing", [{ id: "1.1", text: "a", status: "done" }]) },
    { name: "plan", result: "garbage" },
  ];
  assert.equal(latestPlan(steps).plan.status, "executing");
  assert.equal(latestPlan([{ name: "plan" }]), null);
});

test("planProgress conta done e skipped", () => {
  const r = parsePlanResult(mk("executing", [
    { id: "1.1", text: "a", status: "done" }, { id: "1.2", text: "b", status: "skipped" },
    { id: "1.3", text: "c", status: "failed" }, { id: "1.4", text: "d", status: "open" },
  ]));
  assert.deepEqual(planProgress(r.plan), { done: 2, total: 4 });
});

test("latestPlan exposes abandoned (card without actions)", () => {
  const r = latestPlan([{ name: "plan", result: mk("abandoned", [{ id: "1.1", text: "a", status: "open" }]) }]);
  assert.equal(r.plan.status, "abandoned");
});
