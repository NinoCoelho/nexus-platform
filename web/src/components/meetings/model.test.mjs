import test from "node:test";
import assert from "node:assert/strict";
import { durationLabel, parseTags, profileId , groupByDay, parseTranscript, readProfile, writeProfile } from "./model.ts";

test("duration and tags", () => {
  assert.equal(durationLabel(50), "0 min");
  assert.equal(durationLabel(3900), "1h05");
  assert.deepEqual(parseTags(" a, ,b "), ["a", "b"]);
});

test("profile ids are safe file names", () => {
  assert.equal(profileId("Vendas B2B: Café #1"), "vendas-b2b-cafe-1");
  assert.equal(profileId("../.."), "");
  assert.match(profileId("_x".repeat(80)), /^[a-z0-9][a-z0-9_-]{0,59}$/);
});

test("transcript lines keep speaker, time and hand-added notes", () => {
  const lines = parseTranscript("[00:00:05] **Você:** oi\n[00:00:09] > **Captura: App** tela\n");
  assert.deepEqual(lines, [
    { at: "00:00:05", note: false, who: "Você", text: "oi" },
    { at: "00:00:09", note: true, who: "Captura: App", text: "tela" },
  ]);
  assert.equal(parseTranscript("free text\nmore"), null);
  assert.equal(parseTranscript(""), null);
});

test("editing a profile keeps the other front matter keys", () => {
  const before = "---\nname: Vendas\nrefs: [a.md]\n---\n\nold\n";
  const after = writeProfile(before, "Sales: EU", "new");
  assert.equal(after, '---\nname: "Sales: EU"\nrefs: [a.md]\n---\n\nnew\n');
  assert.deepEqual(readProfile(after, "x"), { name: "Sales: EU", persona: "new" });
  assert.deepEqual(readProfile("just text", "x"), { name: "x", persona: "just text" });
});

test("meetings are grouped by day in order", () => {
  const groups = groupByDay([{ started: "2026-12-29T14:00:00" }, { started: "2026-12-29T09:00:00" }, { started: "" }]);
  assert.deepEqual(groups.map((g) => [g.day, g.items.length]), [["2026-12-29", 2], ["", 1]]);
});
