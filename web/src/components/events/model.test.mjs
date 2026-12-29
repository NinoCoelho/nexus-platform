// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { test } from "node:test";
import assert from "node:assert/strict";
import { canDiscard, canRetry, canRunAgain, parseBlock, selectable } from "./model.ts";

test("which states accept which action", () => {
  assert.deepEqual(["failed", "blocked", "discarded", "ok", "running"].map(canRetry), [true, true, true, false, false]);
  assert.deepEqual(["failed", "pending", "running", "ok"].map(canDiscard), [true, true, false, false]);
  assert.equal(canRunAgain("ok"), true);
  assert.equal(canRunAgain("running"), false);
});

test("block keys and selection", () => {
  assert.deepEqual(parseBlock("auth:m365"), { kind: "auth", target: "m365" });
  assert.deepEqual(parseBlock("conn:crm:eu"), { kind: "conn", target: "crm:eu" });
  const items = [{ id: "a", state: "failed" }, { id: "b", state: "ok" }];
  assert.deepEqual(selectable(items, new Set(["a", "b", "gone"]), canRetry), ["a"]);
});
