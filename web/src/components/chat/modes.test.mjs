// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { nextMode, parseMode, sendMode, loadModelByMode, MODEL_BY_MODE_KEY } from "./modes.ts";

const store = (v) => ({ getItem: (k) => (k === MODEL_BY_MODE_KEY ? v : null) });

test("nextMode alterna auto <-> plan", () => {
  assert.equal(nextMode("auto"), "plan");
  assert.equal(nextMode("plan"), "auto");
});

test("parseMode: execute legado e lixo viram auto", () => {
  assert.equal(parseMode("plan"), "plan");
  assert.equal(parseMode("execute"), "auto");
  assert.equal(parseMode("x"), "auto");
  assert.equal(parseMode(null), "auto");
});

test("sendMode: execute only with a turn in progress and plan approved/executing", () => {
  assert.equal(sendMode("plan", "executing", true), "execute");
  assert.equal(sendMode("plan", "approved", true), "execute");
  assert.equal(sendMode("plan", "executing", false), "plan");
  assert.equal(sendMode("plan", "draft", true), "plan");
  assert.equal(sendMode("auto", "done", true), "auto");
  assert.equal(sendMode("auto", null, true), "auto");
});

test("loadModelByMode seeds both slots with the legacy model", () => {
  assert.deepEqual(loadModelByMode(store(null), "gpt-x"), { auto: "gpt-x", plan: "gpt-x", execute: "gpt-x" });
  assert.deepEqual(loadModelByMode(null, "auto"), { auto: "auto", plan: "auto", execute: "auto" });
});

test("loadModelByMode respects the saved value (including execute) and fills in what's missing", () => {
  const s = store(JSON.stringify({ plan: "opus", execute: "x" }));
  assert.deepEqual(loadModelByMode(s, "auto"), { auto: "auto", plan: "opus", execute: "x" });
  assert.deepEqual(loadModelByMode(store("{bad"), "m"), { auto: "m", plan: "m", execute: "m" });
});

import { applyRoleDefaults, saveModelChoice } from "./modes.ts";

test("applyRoleDefaults only fills modes without a saved choice", () => {
  const cur = { auto: "auto", plan: "auto", execute: "auto" };
  assert.deepEqual(applyRoleDefaults(store(null), cur, { plan: "opus", execute: "glm" }), { auto: "auto", plan: "opus", execute: "glm" });
  const s = store(JSON.stringify({ plan: "mine" }));
  assert.deepEqual(applyRoleDefaults(s, { ...cur, plan: "mine" }, { plan: "opus", execute: "glm" }), { auto: "auto", plan: "mine", execute: "glm" });
  assert.deepEqual(applyRoleDefaults(store(null), cur, {}), cur, "no gateway default, nothing changes");
});

test("saveModelChoice writes only the chosen mode, preserving the rest", () => {
  const mem = {};
  const st = { getItem: (k) => mem[k] ?? null, setItem: (k, v) => { mem[k] = v; } };
  saveModelChoice(st, "plan", "opus");
  saveModelChoice(st, "execute", "glm");
  assert.deepEqual(JSON.parse(mem[MODEL_BY_MODE_KEY]), { plan: "opus", execute: "glm" });
  assert.doesNotThrow(() => saveModelChoice({ getItem: () => null, setItem: () => { throw new Error("cheio"); } }, "plan", "x"));
});
