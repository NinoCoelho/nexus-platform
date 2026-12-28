import test from "node:test";
import assert from "node:assert/strict";
import { durationLabel, parseTags, profileId } from "./model.ts";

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
