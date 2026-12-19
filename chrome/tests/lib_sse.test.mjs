// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { createSseParser, parseFrame, readSse, eventData, AuthEventSource } from "../lib/sse.js";

test("ignores comments and pings", () => {
  const p = createSseParser();
  const out = p.push(": ping\n\nevent: delta\ndata: {\"t\":\"a\"}\n\n: ping 2\n\n");
  assert.equal(out.length, 1);
  assert.equal(out[0].event, "delta");
  assert.deepEqual(eventData(out[0]), { t: "a" });
});

test("frames split across several chunks, and CRLF", () => {
  const p = createSseParser();
  assert.deepEqual(p.push("event: a\r\nda"), []);
  assert.deepEqual(p.push("ta: 1\r\n"), []);
  const out = p.push("\r\nevent: b\ndata: 2\n\n");
  assert.deepEqual(out.map((e) => [e.event, e.data]), [["a", "1"], ["b", "2"]]);
});

test("multiline data and an invalid frame do not break it", () => {
  assert.equal(parseFrame("event: x"), null);
  assert.equal(parseFrame("lixo qualquer"), null);
  assert.equal(parseFrame("data: a\ndata: b").data, "a\nb");
  assert.deepEqual(eventData({ data: "não é json" }), { text: "não é json" });
});

test("typed JSON object without SSE fields becomes an event", () => {
  const ev = parseFrame('{"type":"done","x":1}');
  assert.equal(ev.event, "done");
});

test("readSse delivers events and a handler that throws does not interrupt", async () => {
  const enc = new TextEncoder();
  const body = new ReadableStream({
    start(c) {
      c.enqueue(enc.encode(": ping\n\nevent: a\ndata: 1\n\nevent: b\nda"));
      c.enqueue(enc.encode("ta: 2\n\nevent: c\ndata: 3"));
      c.close();
    },
  });
  const seen = [];
  await readSse({ body }, (ev) => {
    seen.push(ev.event);
    if (ev.event === "a") throw new Error("boom");
  });
  assert.deepEqual(seen, ["a", "b", "c"]); // "c" chegou pelo flush de fim de stream
});

test("AuthEventSource dispatches by type and stops on 401", async () => {
  const enc = new TextEncoder();
  let calls = 0;
  const open = async () => {
    calls += 1;
    if (calls === 1) {
      return {
        ok: true,
        status: 200,
        body: new ReadableStream({
          start(c) {
            c.enqueue(enc.encode(": ping\n\nevent: turn_bot\ndata: {\"bot\":\"x\"}\n\n"));
            c.close();
          },
        }),
      };
    }
    return { ok: false, status: 401 };
  };
  const got = [];
  const closed = new Promise((resolve) => {
    const es = new AuthEventSource(open, { retryMs: 1, onclose: resolve });
    es.addEventListener("turn_bot", (e) => got.push(JSON.parse(e.data)));
  });
  assert.equal(await closed, 401);
  assert.deepEqual(got, [{ bot: "x" }]);
});
