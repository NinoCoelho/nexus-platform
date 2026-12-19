// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as m from "./directoryModel.ts";

test("canSearch: minimum of 2 characters, ignores spaces", () => {
  assert.equal(m.canSearch(""), false);
  assert.equal(m.canSearch("a"), false);
  assert.equal(m.canSearch(" a "), false);
  assert.equal(m.canSearch("ab"), true);
  assert.equal(m.canSearch("a", 0), true);
});

test("mapUsers: name+email, email only, id only", () => {
  const r = m.mapUsers([{ id: "1", display_name: "Ana", email: "a@x.io" }, { id: "2", display_name: "", email: "b@x.io" }, { id: "3" }]);
  assert.deepEqual(r[0], { id: "1", label: "Ana", sub: "a@x.io" });
  assert.deepEqual(r[1], { id: "2", label: "b@x.io", sub: undefined });
  assert.equal(r[2].label, "3");
  assert.equal(m.chipText(r[0]), "Ana (a@x.io)");
  assert.equal(m.chipText(r[1]), "b@x.io");
});

test("mapGroups", () => assert.deepEqual(m.mapGroups([{ id: "g", name: "Externos" }]), [{ id: "g", label: "Externos" }]));

test("mergeLabels/resolveItem: label persists and unknown ID becomes the ID itself", () => {
  let k = m.mergeLabels({}, [{ id: "g1", label: "Externos" }]);
  k = m.mergeLabels(k, [{ id: "g2", label: "RH" }]);
  assert.equal(m.resolveItem(k, "g1").label, "Externos");
  assert.deepEqual(m.resolveItem(k, "zzz"), { id: "zzz", label: "zzz" });
});

test("toggleId/selectable/serializeIds", () => {
  assert.deepEqual(m.toggleId(["a"], "b"), ["a", "b"]);
  assert.deepEqual(m.toggleId(["a", "b"], "a"), ["b"]);
  assert.deepEqual(m.selectable([{ id: "a", label: "A" }, { id: "b", label: "B" }], ["a"]).map((o) => o.id), ["b"]);
  assert.deepEqual(m.serializeIds([" a ", "a", "", "b"]), ["a", "b"]);
});

test("moveActive: circular", () => {
  assert.equal(m.moveActive(-1, 3, "ArrowDown"), 0);
  assert.equal(m.moveActive(2, 3, "ArrowDown"), 0);
  assert.equal(m.moveActive(0, 3, "ArrowUp"), 2);
  assert.equal(m.moveActive(1, 3, "ArrowUp"), 0);
  assert.equal(m.moveActive(0, 0, "ArrowDown"), -1);
});

test("debounce: only the last call fires; cancel prevents it", async () => {
  const calls = [];
  const d = m.debounce((x) => calls.push(x), 20);
  d(1); d(2); d(3);
  await new Promise((r) => setTimeout(r, 50));
  assert.deepEqual(calls, [3]);
  d(4); d.cancel();
  await new Promise((r) => setTimeout(r, 50));
  assert.deepEqual(calls, [3]);
});

test("dirErrorKind", () => {
  assert.equal(m.dirErrorKind(403), "forbidden");
  assert.equal(m.dirErrorKind(429), "rate");
  assert.equal(m.dirErrorKind(422), "short");
  assert.equal(m.dirErrorKind(500), "other");
});
