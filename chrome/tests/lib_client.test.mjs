// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { createClient, ApiError, describeError } from "../lib/client.js";
import { startCommandLoop } from "../lib/commands.js";

function fakeFetch(handler) {
  const calls = [];
  const f = async (url, init) => {
    calls.push({ url, init });
    const r = await handler(url, init, calls.length);
    return new Response(r.body === undefined ? null : typeof r.body === "string" ? r.body : JSON.stringify(r.body), { status: r.status || 200 });
  };
  f.calls = calls;
  return f;
}

const state = { origin: "https://nexus.test", token: "TOK" };

test("/api/* carries Bearer, no cookies, and only to the configured origin", async () => {
  const f = fakeFetch(() => ({ body: [{ id: "main" }] }));
  const c = createClient(() => state, { fetchImpl: f });
  assert.deepEqual(await c.json("/bots"), [{ id: "main" }]);
  assert.equal(f.calls[0].url, "https://nexus.test/api/bots");
  assert.equal(f.calls[0].init.headers.Authorization, "Bearer TOK");
  assert.equal(f.calls[0].init.credentials, "omit");
});

test("rejects absolute URL (token never leaks to another origin)", async () => {
  const f = fakeFetch(() => ({ body: {} }));
  const c = createClient(() => state, { fetchImpl: f });
  await assert.rejects(c.json("https://evil.test/x"));
  await assert.rejects(c.json("//evil.test/x"));
  assert.equal(f.calls.length, 0);
});

test("login sends no token and uses /auth/login", async () => {
  const f = fakeFetch(() => ({ body: { token: "N" } }));
  const c = createClient(() => state, { fetchImpl: f });
  await c.login("a@b.c", "pw");
  assert.equal(f.calls[0].url, "https://nexus.test/auth/login");
  assert.equal(f.calls[0].init.headers.Authorization, undefined);
  assert.deepEqual(JSON.parse(f.calls[0].init.body), { email: "a@b.c", password: "pw" });
});

test("authenticated 401 fires onAuthLost; login 401 does not", async () => {
  let lost = 0;
  const f = fakeFetch(() => ({ status: 401, body: { detail: "unauthorized" } }));
  const c = createClient(() => state, { fetchImpl: f, onAuthLost: () => { lost += 1; } });
  await assert.rejects(c.json("/bots"), (e) => e instanceof ApiError && e.status === 401);
  assert.equal(lost, 1);
  await assert.rejects(c.login("a", "b"));
  assert.equal(lost, 1);
});

test("error messages in pt-BR", () => {
  assert.match(describeError(new ApiError(401, "")), /Sessão expirada/);
  assert.match(describeError(new TypeError("fetch failed")), /servidor/);
});

test("command loop: delivers, reports an error if the executor throws, stops on 401", async () => {
  const sent = [];
  let n = 0;
  const client = {
    commands: async () => {
      n += 1;
      if (n === 1) return { commands: [{ id: "c1", args: { action: "read" } }, { id: "c2", args: { action: "click" } }, { bad: true }] };
      const e = new Error("x"); e.status = 401; throw e;
    },
    sendResult: async (id, p) => { sent.push([id, p]); },
  };
  const states = [];
  const loop = startCommandLoop({
    client, clientId: "p",
    onCommand: async (cmd) => { if (cmd.id === "c2") throw new Error("falhou"); },
    onState: (s) => states.push(s),
  });
  await loop.done;
  assert.equal(sent.length, 1);
  assert.equal(sent[0][0], "c2");
  assert.equal(sent[0][1].ok, false);
  assert.deepEqual(states, ["online", "auth"]);
});

test("command loop: network error waits and retries", async () => {
  let n = 0;
  const waits = [];
  const client = {
    commands: async () => {
      n += 1;
      if (n < 3) throw new TypeError("rede");
      const e = new Error("x"); e.status = 401; throw e;
    },
    sendResult: async () => {},
  };
  const loop = startCommandLoop({ client, clientId: "p", onCommand: async () => {}, sleep: async (ms) => { waits.push(ms); } });
  await loop.done;
  assert.deepEqual(waits, [1000, 2000]);
});

test("pair and deviceToken send no Authorization; same for unpair", async () => {
  const f = fakeFetch(() => ({ body: { ok: true } }));
  const c = createClient(() => state, { fetchImpl: f });
  await c.pair("ABCD-EFGH", "Chrome");
  await c.deviceToken("DEV");
  await c.unpair("DEV");
  assert.deepEqual(
    f.calls.map((x) => x.url),
    ["https://nexus.test/ext/pair", "https://nexus.test/ext/device-token", "https://nexus.test/ext/unpair"],
  );
  for (const call of f.calls) assert.equal(call.init.headers.Authorization, undefined);
  assert.deepEqual(JSON.parse(f.calls[0].init.body), { code: "ABCD-EFGH", name: "Chrome" });
  assert.deepEqual(JSON.parse(f.calls[1].init.body), { device_token: "DEV" });
});

test("pairing/renewal 401 does NOT fire onAuthLost (it is unauthenticated)", async () => {
  let lost = 0;
  const f = fakeFetch(() => ({ status: 401, body: { code: "device_revoked" } }));
  const c = createClient(() => state, { fetchImpl: f, onAuthLost: () => lost++ });
  await assert.rejects(() => c.deviceToken("X"), (e) => e instanceof ApiError && e.status === 401);
  assert.equal(lost, 0);
});
