// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { createSseParser, backoffMs, isNewer } from "./liveModel.ts";

test("parser junta frames quebrados entre chunks e ignora heartbeat", () => {
  const p = createSseParser();
  assert.deepEqual(p('event: hello\ndata: {"vers'), []);
  assert.deepEqual(p('ion": 3}\n\n: ping\n\nevent: version\ndata: {"version": 4}\n\n'), [
    { type: "hello", version: 3 },
    { type: "version", version: 4 },
  ]);
  assert.deepEqual(p("event: unpublished\r\ndata: {}\r\n\r\n"), [{ type: "unpublished" }]);
  assert.deepEqual(p("event: x\ndata: {bad\n\n"), []);
});

test("backoff exponencial limitado", () => {
  assert.equal(backoffMs(0), 1000);
  assert.equal(backoffMs(3), 8000);
  assert.equal(backoffMs(20), 30000);
});

test("isNewer", () => {
  assert.equal(isNewer(2, 3), true);
  assert.equal(isNewer(3, 3), false);
  assert.equal(isNewer(3, 2), false);
  assert.equal(isNewer(null, 1), true);
  assert.equal(isNewer(1, null), false);
});
