// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";

globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { sseStream } = await import("./api.ts");

function stubFetch(chunks) {
  const state = { cancelled: false };
  const enc = new TextEncoder();
  let i = 0;
  const body = new ReadableStream({
    pull(c) { i < chunks.length ? c.enqueue(enc.encode(chunks[i++])) : c.close(); },
    cancel() { state.cancelled = true; },
  });
  globalThis.fetch = async () => new Response(body, { status: 200 });
  return state;
}

test("sseStream parses frames, ignores keepalive comments", async () => {
  stubFetch([": ping\n\n", 'event: a\ndata: {"x":1}\n\n', "data: plain\r\n\r\n"]);
  const got = [];
  for await (const f of sseStream("GET", "/x")) got.push(f);
  assert.deepEqual(got, [{ event: "a", data: '{"x":1}' }, { event: undefined, data: "plain" }]);
});

test("sseStream cancels the reader when the consumer returns early", async () => {
  const st = stubFetch(['data: {"a":1}\n\n', 'data: {"a":2}\n\n', 'data: {"a":3}\n\n']);
  for await (const f of sseStream("GET", "/x")) { assert.ok(f.data); break; }
  assert.equal(st.cancelled, true);
});
