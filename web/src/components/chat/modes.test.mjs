import test from "node:test";
import assert from "node:assert/strict";
import { nextMode, parseMode, loadModelByMode, MODEL_BY_MODE_KEY } from "./modes.ts";

const store = (v) => ({ getItem: (k) => (k === MODEL_BY_MODE_KEY ? v : null) });

test("nextMode cicla auto → plan → execute → auto", () => {
  assert.equal(nextMode("auto"), "plan");
  assert.equal(nextMode("plan"), "execute");
  assert.equal(nextMode("execute"), "auto");
});

test("parseMode cai em auto para valor desconhecido", () => {
  assert.equal(parseMode("plan"), "plan");
  assert.equal(parseMode("x"), "auto");
  assert.equal(parseMode(null), "auto");
});

test("loadModelByMode semeia os três modos com o modelo legado", () => {
  assert.deepEqual(loadModelByMode(store(null), "gpt-x"), { auto: "gpt-x", plan: "gpt-x", execute: "gpt-x" });
  assert.deepEqual(loadModelByMode(null, "auto"), { auto: "auto", plan: "auto", execute: "auto" });
});

test("loadModelByMode respeita o salvo e completa o que falta", () => {
  const s = store(JSON.stringify({ plan: "opus" }));
  assert.deepEqual(loadModelByMode(s, "auto"), { auto: "auto", plan: "opus", execute: "auto" });
  assert.deepEqual(loadModelByMode(store("{bad"), "m"), { auto: "m", plan: "m", execute: "m" });
});
