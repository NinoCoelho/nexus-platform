import assert from "node:assert/strict";
import { test } from "node:test";
import { actions, catalogKey, gigabytes, percent } from "./model.ts";

const base = { id: "a", size: 1000, downloaded: 0, fits: true, linked: false, in_use: false, state: "absent" };
const view = (models, unavailable = null) => ({ unavailable, ram_gb: 32, models });
const of = (patch, others = [], unavailable) => {
  const m = { ...base, ...patch };
  return actions(m, view([m, ...others], unavailable));
};

test("actions of each state", () => {
  assert.deepEqual(of({}), ["download"]);
  assert.deepEqual(of({ state: "downloading", downloaded: 5 }), ["cancel"]);
  assert.deepEqual(of({ state: "cancelled", downloaded: 5 }), ["resume", "remove"]);
  assert.deepEqual(of({ state: "error" }), ["download"]);
  assert.deepEqual(of({ state: "ready" }), ["use", "remove"]);
  assert.deepEqual(of({ state: "ready", in_use: true }), ["remove"]);
});

test("nothing to download or use without memory, engine, or while another downloads", () => {
  assert.deepEqual(of({ fits: false }), []);
  assert.deepEqual(of({ state: "ready", fits: false }), ["remove"]);
  assert.deepEqual(of({}, [], "macos_too_old"), []);
  assert.deepEqual(of({}, [{ ...base, id: "b", state: "downloading" }]), []);
  assert.deepEqual(of({ linked: true, size: 0 }), ["remove"]);
});

test("percent reaches 100 only when verified", () => {
  assert.equal(percent({ ...base, state: "downloading", downloaded: 1000 }), 99);
  assert.equal(percent({ ...base, state: "ready", downloaded: 1000 }), 100);
  assert.equal(percent({ ...base, size: 0 }), 0);
});

test("sizes as in Finder", () => {
  assert.equal(gigabytes(20_400_000_000, String), "20.4 GB");
  assert.equal(gigabytes(20_000_000, String), "20 MB");
});

test("the catalog is read again when a model is installed or chosen, not on progress", () => {
  const key = (p) => catalogKey(view([{ ...base, ...p }]));
  assert.equal(key({ state: "downloading", downloaded: 1 }), key({ state: "downloading", downloaded: 9 }));
  assert.notEqual(key({ state: "ready" }), key({ state: "ready", in_use: true }));
});
