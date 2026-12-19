// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as m from "./slidesModel.ts";

const S = (id, extra = {}) => ({ id, title: id, level: 1, part: 1, parts: 1, kind: "text", markdown: "x", duration: 10, ...extra });

test("parseSlides: saneia campos e descarta entradas sem id", () => {
  const out = m.parseSlides([{ id: "a", title: "A", level: 9, kind: "zzz", duration: "7" }, { title: "sem id" }, null]);
  assert.equal(out.length, 1);
  assert.deepEqual([out[0].level, out[0].kind, out[0].duration, out[0].parts], [6, "text", 7, 1]);
  assert.deepEqual(m.parseSlides(undefined), []);
});

test("nextIndex/prevIndex are circular", () => {
  assert.equal(m.nextIndex(2, 3), 0);
  assert.equal(m.prevIndex(0, 3), 2);
  assert.equal(m.nextIndex(0, 0), 0);
});

test("preserveIndex: same id, nearest neighbor and clamp", () => {
  const prev = [S("a"), S("b"), S("c"), S("d")];
  assert.equal(m.preserveIndex(prev, 2, [S("x"), S("c"), S("a")]), 1);
  // c vanished: the next one (d) beats the previous (b) on a distance tie
  assert.equal(m.preserveIndex(prev, 2, [S("a"), S("b"), S("d")]), 2);
  // c and d vanished: b is the nearest
  assert.equal(m.preserveIndex(prev, 2, [S("z"), S("b")]), 1);
  // nada em comum: clamp
  assert.equal(m.preserveIndex(prev, 3, [S("p"), S("q")]), 1);
  assert.equal(m.preserveIndex(prev, 1, []), 0);
});

test("slideDuration: manual without timer, TV always automatic", () => {
  assert.equal(m.slideDuration(S("a", { duration: 0 }), "manual", false), 0);
  assert.equal(m.slideDuration(S("a", { duration: 20 }), "auto", false), 20);
  const tv = m.slideDuration(S("a", { duration: 0, markdown: "palavra ".repeat(33) }), "manual", true);
  assert.equal(Math.round(tv), 10); // 3 + 33/5
  assert.equal(m.slideDuration(S("a", { duration: 0, kind: "table" }), "manual", true), 8);
});

test("estimateDuration respeita limites 5..40", () => {
  assert.equal(m.estimateDuration({ kind: "text", markdown: "oi" }), 5);
  assert.equal(m.estimateDuration({ kind: "text", markdown: "w ".repeat(5000) }), 40);
});

test("remainingSeconds/progressFraction", () => {
  assert.equal(m.remainingSeconds(10, 4000), 6);
  assert.equal(m.remainingSeconds(10, 99000), 0);
  assert.equal(m.progressFraction(10, 2500), 0.25);
  assert.equal(m.progressFraction(0, 2500), 0);
  assert.equal(m.progressFraction(10, 99999), 1);
});

test("tick: accumulates, advances when exhausted, ignores pause and manual", () => {
  assert.deepEqual(m.tick({ idx: 0, elapsed: 0 }, 100, 1, 3, false), { idx: 0, elapsed: 100 });
  assert.deepEqual(m.tick({ idx: 2, elapsed: 900 }, 100, 1, 3, false), { idx: 0, elapsed: 0 });
  assert.deepEqual(m.tick({ idx: 0, elapsed: 50 }, 100, 1, 3, true), { idx: 0, elapsed: 50 });
  assert.deepEqual(m.tick({ idx: 0, elapsed: 50 }, 100, 0, 3, false), { idx: 0, elapsed: 50 });
});

test("parseIntervalInput e titleSizeClass", () => {
  assert.equal(m.parseIntervalInput("auto"), "auto");
  assert.equal(m.parseIntervalInput("manual"), "manual");
  assert.equal(m.parseIntervalInput("20"), 20);
  assert.equal(m.parseIntervalInput("4"), null);
  assert.equal(m.parseIntervalInput("301"), null);
  assert.equal(m.titleSizeClass(0), "lvl-1");
  assert.equal(m.titleSizeClass(9), "lvl-6");
});

test("parseOutline: saneia e descarta sem ref", () => {
  const out = m.parseOutline([{ level: 2, title: "B", ref: "A > B", ordinal: 1, words: 12 }, { title: "x" }]);
  assert.deepEqual(out, [{ level: 2, title: "B", ref: "A > B", ordinal: 1, words: 12 }]);
});

test("parseSlides: merged slide blocks (weight = paragraphs; <2 blocks is ignored)", () => {
  const b = [{ title: "A", markdown: "x", paragraphs: 2 }, { title: "B", markdown: "y", paragraphs: 0 }, { markdown: 3 }];
  const [s] = m.parseSlides([{ id: "a", blocks: b }]);
  assert.deepEqual(s.blocks, [{ title: "A", markdown: "x", paragraphs: 2 }, { title: "B", markdown: "y", paragraphs: 1 }]);
  assert.equal(m.parseSlides([{ id: "a", blocks: [b[0]] }])[0].blocks, undefined);
});
