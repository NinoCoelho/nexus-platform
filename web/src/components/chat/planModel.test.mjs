// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { parsePlanResult, latestPlan, planProgress, applyFreshPlan } from "./planModel.ts";

const mkAt = (path, status, steps) => JSON.stringify({
  ok: true, path,
  plan: { title: "T", status, current_phase: 1, log: [],
    phases: [{ name: "P1", gate: "auto", exit_check: "ok", steps }] },
});
const mk = (status, steps) => mkAt("plans/a.md", status, steps);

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

const fresh = (status, steps) => parsePlanResult(mk(status, steps));
const asst = (tools, planResult) => ({ role: "assistant", content: "ok", tools, planResult });
const step = (name, result, i = 1) => ({ id: `${name}#${i}`, name, status: "done", startedAt: 5, result });

test("applyFreshPlan substitui o result do último step plan", () => {
  const messages = [asst([
    step("plan", mk("draft", [{ id: "1.1", text: "a", status: "open" }]), 1),
    step("bash", "x", 2),
    step("plan", mk("executing", [{ id: "1.1", text: "a", status: "open" }]), 3),
  ])];
  const out = applyFreshPlan(messages, fresh("executing", [{ id: "1.1", text: "a", status: "done" }]));
  assert.notEqual(out, messages);
  assert.equal(out[0].tools[0], messages[0].tools[0]);
  assert.equal(out[0].tools[1], messages[0].tools[1]);
  assert.notEqual(out[0].tools[2], messages[0].tools[2]);
  assert.equal(out[0].tools[2].name, "plan");
  assert.equal(out[0].tools[2].id, "plan#3");
  assert.equal(out[0].tools[2].startedAt, 5);
  const r = parsePlanResult(out[0].tools[2].result);
  assert.equal(r.plan.status, "executing");
  assert.equal(r.plan.phases[0].steps[0].status, "done");
});

test("applyFreshPlan define planResult quando não há step", () => {
  const messages = [asst(
    [step("bash", "x", 1)],
    parsePlanResult(mk("draft", [{ id: "1.1", text: "a", status: "open" }])),
  )];
  const f = fresh("approved", [{ id: "1.1", text: "a", status: "done" }]);
  const out = applyFreshPlan(messages, f);
  assert.notEqual(out, messages);
  assert.equal(out[0].planResult, f);
  assert.equal(out[0].tools, messages[0].tools);
});

test("applyFreshPlan é no-op sem plano, outro path ou estado idêntico", () => {
  const f = fresh("executing", [{ id: "1.1", text: "a", status: "done" }]);
  const noPlan = [{ role: "user", content: "oi" }, asst([step("bash", "x", 1)])];
  assert.equal(applyFreshPlan(noPlan, f), noPlan);
  const otherStep = [asst([step("plan", mkAt("plans/b.md", "executing", [{ id: "1.1", text: "a", status: "open" }]), 1)])];
  assert.equal(applyFreshPlan(otherStep, f), otherStep);
  const otherFb = [asst([step("bash", "x", 1)], parsePlanResult(mkAt("plans/b.md", "draft", [])))];
  assert.equal(applyFreshPlan(otherFb, f), otherFb);
  const sameStep = [asst([step("plan", mk("executing", [{ id: "1.1", text: "a", status: "done" }]), 1)])];
  assert.equal(applyFreshPlan(sameStep, fresh("executing", [{ id: "1.1", text: "a", status: "done" }])), sameStep);
  const sameFb = [asst([step("bash", "x", 1)], parsePlanResult(mk("draft", [{ id: "1.1", text: "a", status: "open" }])))];
  assert.equal(applyFreshPlan(sameFb, fresh("draft", [{ id: "1.1", text: "a", status: "open" }])), sameFb);
});
