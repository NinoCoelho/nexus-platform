// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import {
  nextMode, parseMode, sendMode, modelForTurn, slotValue, roleDefaults, buildChatBody,
  parseModelBy, reasoningUnsupported, ctxSnapshot, ctxZone, parseReasoning,
} from "../lib/chat-modes.js";
import { parsePlanResult, planProgress, activeStepId, cleanStepText } from "../lib/plan.js";

test("mode toggles and legacy values fall back to auto", () => {
  assert.equal(nextMode("auto"), "plan");
  assert.equal(nextMode("plan"), "auto");
  assert.equal(parseMode("execute"), "auto");
  assert.equal(parseMode("plan"), "plan");
});

test("execute only exists while an approved/executing plan runs a turn", () => {
  assert.equal(sendMode("plan", "approved", true), "execute");
  assert.equal(sendMode("auto", "executing", true), "execute");
  assert.equal(sendMode("auto", "approved", false), "auto");
  assert.equal(sendMode("plan", "draft", true), "plan");
});

test("model per slot: saved choice > role default > auto choice", () => {
  const saved = parseModelBy({ auto: "m-auto", plan: "m-plan" });
  const defs = { plan: "d-plan", execute: "d-exec" };
  assert.equal(modelForTurn("auto", saved, defs, saved.auto), "m-auto");
  assert.equal(modelForTurn("plan", saved, defs, saved.auto), "m-plan");
  assert.equal(modelForTurn("execute", saved, defs, saved.auto), "d-exec");
  assert.equal(modelForTurn("execute", parseModelBy({}), {}, ""), "");
  // an explicit "" (user chose Auto for the slot) is kept: neither default nor the auto slot overrides it
  assert.equal(modelForTurn("plan", parseModelBy({ plan: "" }), defs, "m"), "");
  assert.equal(slotValue("plan", parseModelBy({ auto: "a" }), {}), "a");
});

test("role defaults come from the catalog flags", () => {
  assert.deepEqual(
    roleDefaults([{ name: "a" }, { name: "b", default_plan: true }, { name: "c", default_execute: true }]),
    { plan: "b", execute: "c" },
  );
});

test("chat body always carries mode; reasoning only when not auto", () => {
  const b = buildChatBody({ text: "hi", sessionId: "s", projectId: "p", model: "", mode: "", reasoning: "auto" });
  assert.deepEqual(b, { message: "hi", surface: "chrome-extension", session_id: "s", project_id: "p", mode: "auto" });
  const c = buildChatBody({ text: "x", model: "strategy:economy", mode: "plan", reasoning: "high" });
  assert.equal(c.model, "strategy:economy");
  assert.equal(c.mode, "plan");
  assert.deepEqual(c.inference, { reasoning: "high" });
  assert.equal(parseReasoning("bogus"), "auto");
});

test("reasoning hidden only when the model is known not to support it", () => {
  const cat = [{ name: "a", reasoning_levels: [] }, { name: "b", reasoning_levels: ["low"] }, { name: "c" }];
  assert.equal(reasoningUnsupported("a", cat), true);
  assert.equal(reasoningUnsupported("b", cat), false);
  assert.equal(reasoningUnsupported("c", cat), false);
  assert.equal(reasoningUnsupported("strategy:local", cat), false);
  assert.equal(reasoningUnsupported("", cat), false);
});

test("context snapshot handles fractions and a missing window", () => {
  assert.equal(ctxSnapshot({}), null);
  const s = ctxSnapshot({ estimated_context_tokens: 500, context_window_tokens: 1000, zone: "yellow" });
  assert.equal(Math.round(s.pct), 50);
  const d = ctxSnapshot({ estimated_context_tokens: 300, pct: 0.3 });
  assert.equal(d.window, 1000);
  assert.equal(ctxZone({ pct: 90 }), "hot");
  assert.equal(ctxZone({ pct: 10, zone: "orange" }), "warn");
});

const PLAN = {
  ok: true,
  path: "plans/x.md",
  plan: {
    title: "T", status: "draft", current_phase: 1,
    phases: [
      { name: "A", gate: "auto", steps: [{ id: "1.1", text: "one", status: "done" }, { id: "1.2", text: "two" }] },
      { name: "B", steps: [{ id: "2.1", text: "{'id': '2.1', 'text': 'three'}", status: "skipped" }] },
    ],
  },
};

test("plan result parses, cleans legacy steps and reports progress", () => {
  const r = parsePlanResult(JSON.stringify(PLAN));
  assert.equal(r.path, "plans/x.md");
  assert.equal(r.plan.phases[1].gate, "user");
  assert.equal(r.plan.phases[1].steps[0].text, "three");
  assert.deepEqual(planProgress(r.plan), { done: 2, total: 3 });
  assert.equal(activeStepId(r.plan), "1.2");
  assert.equal(cleanStepText("plain"), "plain");
});

test("non-plan or failed results are rejected", () => {
  assert.equal(parsePlanResult("not json"), null);
  assert.equal(parsePlanResult({ ok: false }), null);
  assert.equal(parsePlanResult({ ok: true, plan: { title: 1 } }), null);
});
