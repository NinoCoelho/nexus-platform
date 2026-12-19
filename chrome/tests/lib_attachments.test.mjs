// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { createClient } from "../lib/client.js";
import { attachmentsPayload, splitContent, uploadFile, humanSize } from "../lib/attachments.js";
import { buildChatBody } from "../lib/chat-modes.js";

function clientWith(handler) {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    const r = handler(init);
    return new Response(JSON.stringify(r.body ?? {}), { status: r.status || 200 });
  };
  return { c: createClient(() => ({ origin: "https://n.test", token: "T" }), { fetchImpl }), calls };
}

test("FormData goes through untouched: no JSON Content-Type, Bearer kept", async () => {
  const { c, calls } = clientWith(() => ({ body: { uploaded: [{ path: "uploads/a.png", size: 3 }] } }));
  const path = await uploadFile(c, new Blob(["abc"], { type: "image/png" }), "a.png");
  assert.equal(path, "uploads/a.png");
  assert.equal(calls[0].url, "https://n.test/api/vault/upload");
  assert.ok(calls[0].init.body instanceof FormData);
  assert.equal(calls[0].init.body.get("path"), "uploads");
  assert.equal(calls[0].init.headers["Content-Type"], undefined);
  assert.equal(calls[0].init.headers.Authorization, "Bearer T");
});

test("upload errors map to too_large / failed", async () => {
  let r = clientWith(() => ({ status: 413 }));
  await assert.rejects(uploadFile(r.c, new Blob(["x"]), "x"), /too_large/);
  r = clientWith(() => ({ status: 500 }));
  await assert.rejects(uploadFile(r.c, new Blob(["x"]), "x"), /failed/);
  r = clientWith(() => ({ body: { uploaded: [] } }));
  await assert.rejects(uploadFile(r.c, new Blob(["x"]), "x"), /failed/);
});

test("payload keeps only ready attachments; body carries them", () => {
  const list = [
    { path: "uploads/a.png", mime: "image/png" },
    { path: "", mime: "x" },
    { path: "uploads/b", mime: "y", error: "boom" },
  ];
  const p = attachmentsPayload(list);
  assert.deepEqual(p, [{ vault_path: "uploads/a.png", mime_type: "image/png" }]);
  assert.deepEqual(buildChatBody({ text: "t", attachments: p }).attachments, p);
  assert.equal(buildChatBody({ text: "t", attachments: [] }).attachments, undefined);
});

test("history content parts split into text and attachments", () => {
  assert.deepEqual(splitContent("hi"), { text: "hi", attachments: [] });
  const r = splitContent([{ kind: "text", text: "look" }, { vault_path: "uploads/x/pic.png", mime_type: "image/png" }]);
  assert.equal(r.text, "look");
  assert.equal(r.attachments[0].name, "pic.png");
  assert.deepEqual(splitContent(null), { text: "", attachments: [] });
  assert.equal(humanSize(2048), "2 KB");
});
