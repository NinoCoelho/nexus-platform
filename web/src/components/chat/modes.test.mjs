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

test("sendMode: execute só com turno em andamento e plano approved/executing", () => {
  assert.equal(sendMode("plan", "executing", true), "execute");
  assert.equal(sendMode("plan", "approved", true), "execute");
  assert.equal(sendMode("plan", "executing", false), "plan");
  assert.equal(sendMode("plan", "draft", true), "plan");
  assert.equal(sendMode("auto", "done", true), "auto");
  assert.equal(sendMode("auto", null, true), "auto");
});

test("loadModelByMode semeia os dois slots com o modelo legado", () => {
  assert.deepEqual(loadModelByMode(store(null), "gpt-x"), { auto: "gpt-x", plan: "gpt-x", execute: "gpt-x" });
  assert.deepEqual(loadModelByMode(null, "auto"), { auto: "auto", plan: "auto", execute: "auto" });
});

test("loadModelByMode respeita o salvo (inclusive execute) e completa o que falta", () => {
  const s = store(JSON.stringify({ plan: "opus", execute: "x" }));
  assert.deepEqual(loadModelByMode(s, "auto"), { auto: "auto", plan: "opus", execute: "x" });
  assert.deepEqual(loadModelByMode(store("{bad"), "m"), { auto: "m", plan: "m", execute: "m" });
});

import { applyRoleDefaults, saveModelChoice } from "./modes.ts";

test("applyRoleDefaults só preenche modos sem escolha salva", () => {
  const cur = { auto: "auto", plan: "auto", execute: "auto" };
  assert.deepEqual(applyRoleDefaults(store(null), cur, { plan: "opus", execute: "glm" }), { auto: "auto", plan: "opus", execute: "glm" });
  const s = store(JSON.stringify({ plan: "mine" }));
  assert.deepEqual(applyRoleDefaults(s, { ...cur, plan: "mine" }, { plan: "opus", execute: "glm" }), { auto: "auto", plan: "mine", execute: "glm" });
  assert.deepEqual(applyRoleDefaults(store(null), cur, {}), cur, "sem padrão no gateway nada muda");
});

test("saveModelChoice grava só o modo escolhido, preservando o resto", () => {
  const mem = {};
  const st = { getItem: (k) => mem[k] ?? null, setItem: (k, v) => { mem[k] = v; } };
  saveModelChoice(st, "plan", "opus");
  saveModelChoice(st, "execute", "glm");
  assert.deepEqual(JSON.parse(mem[MODEL_BY_MODE_KEY]), { plan: "opus", execute: "glm" });
  assert.doesNotThrow(() => saveModelChoice({ getItem: () => null, setItem: () => { throw new Error("cheio"); } }, "plan", "x"));
});
