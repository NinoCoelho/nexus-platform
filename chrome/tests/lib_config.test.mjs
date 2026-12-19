// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { normalizeOrigin, originPattern, createConfigStore, KEYS } from "../lib/config.js";

function area() {
  const m = new Map();
  return {
    m,
    async get(k) {
      const keys = Array.isArray(k) ? k : [k];
      return Object.fromEntries(keys.filter((x) => m.has(x)).map((x) => [x, m.get(x)]));
    },
    async set(o) { for (const [k, v] of Object.entries(o)) m.set(k, v); },
    async remove(k) { for (const x of Array.isArray(k) ? k : [k]) m.delete(x); },
  };
}

test("normalizeOrigin: https obrigatório fora de localhost", () => {
  assert.equal(normalizeOrigin("nexus.empresa.com").origin, "https://nexus.empresa.com");
  assert.equal(normalizeOrigin("https://nexus.empresa.com/qualquer/coisa").origin, "https://nexus.empresa.com");
  assert.equal(normalizeOrigin("http://localhost:18900").origin, "http://localhost:18900");
  assert.equal(normalizeOrigin("localhost:18900").origin, "http://localhost:18900");
  assert.ok(normalizeOrigin("http://nexus.empresa.com").error);
  assert.ok(normalizeOrigin("ftp://x.com").error);
  assert.ok(normalizeOrigin("https://u:p@x.com").error);
  assert.ok(normalizeOrigin("").error);
});

test("originPattern ignora a porta", () => {
  assert.equal(originPattern("http://localhost:18900"), "http://localhost/*");
  assert.equal(originPattern("https://a.com"), "https://a.com/*");
});

test("token vai para a sessão por padrão e para local só com 'manter conectado'", async () => {
  const local = area(), session = area();
  const store = createConfigStore({ local, session });
  await store.saveSession({ token: "T1", expiresAt: "x", user: { id: 1 } }, { email: "a@b.c", remember: false });
  assert.equal(session.m.get(KEYS.token), "T1");
  assert.equal(local.m.has(KEYS.token), false);
  assert.equal((await store.load()).token, "T1");
  await store.saveSession({ token: "T2" }, { email: "a@b.c", remember: true });
  assert.equal(local.m.get(KEYS.token), "T2");
  assert.equal(session.m.has(KEYS.token), false); // sem cópia velha
  assert.equal((await store.load()).token, "T2");
});

test("trocar de origem descarta o token do servidor anterior", async () => {
  const local = area(), session = area();
  const store = createConfigStore({ local, session });
  await store.changeOrigin("https://a.com");
  await store.saveSession({ token: "T" }, { remember: false });
  await store.changeOrigin("https://a.com"); // mesma origem: mantém
  assert.equal((await store.load()).token, "T");
  await store.changeOrigin("https://b.com");
  const st = await store.load();
  assert.equal(st.origin, "https://b.com");
  assert.equal(st.token, "");
});

test("logout limpa o token mas mantém origem e e-mail", async () => {
  const local = area(), session = area();
  const store = createConfigStore({ local, session });
  await store.changeOrigin("https://a.com");
  await store.saveSession({ token: "T" }, { email: "u@x.com", remember: true });
  await store.clearSession();
  const st = await store.load();
  assert.deepEqual([st.token, st.origin, st.email], ["", "https://a.com", "u@x.com"]);
});

test("token de dispositivo: persiste, sobrevive a clearSession e some em clearDevice", async () => {
  const local = area(), session = area();
  const store = createConfigStore({ local, session });
  await store.changeOrigin("https://a.com");
  await store.saveDevice("DEV1");
  await store.saveSession({ token: "JWT" }, { email: "u@x.com", remember: false });
  assert.equal(local.m.get(KEYS.device), "DEV1"); // só em storage.local, nunca em session
  assert.equal(session.m.has(KEYS.device), false);
  await store.clearSession(); // 401 transitório: o segredo do dispositivo fica
  assert.equal((await store.load()).deviceToken, "DEV1");
  await store.clearDevice(); // "Sair"
  assert.equal((await store.load()).deviceToken, "");
});

test("trocar de servidor apaga o token de dispositivo do anterior", async () => {
  const local = area(), session = area();
  const store = createConfigStore({ local, session });
  await store.changeOrigin("https://a.com");
  await store.saveDevice("DEV-A");
  await store.changeOrigin("https://b.com");
  assert.equal((await store.load()).deviceToken, "");
});
