// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Frontend i18n tests (node:test, no dependencies). Requires Node >= 22.6 (type stripping).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DICTS, LANGS, resolveLang, matchLang, t, rich, fill } from "./src/i18n.ts";

const ph = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",");
const keys = Object.keys(DICTS.pt);

test("all keys exist in pt/en/es, non-empty and with the same {placeholders}", () => {
  for (const lang of LANGS) {
    assert.deepEqual(Object.keys(DICTS[lang]).sort(), [...keys].sort(), `chaves de ${lang}`);
  }
  for (const k of keys) {
    for (const lang of LANGS) {
      assert.ok(DICTS[lang][k].trim().length > 0, `${lang}:${k} vazio`);
      assert.equal(ph(DICTS[lang][k]), ph(DICTS.pt[k]), `placeholders of ${k} in ${lang}`);
    }
  }
});

test("**bold** markup and \\n consistent across languages", () => {
  for (const k of keys) {
    const bold = (s) => (s.match(/\*\*/g) ?? []).length;
    const br = (s) => (s.match(/\n/g) ?? []).length;
    for (const lang of LANGS) {
      assert.equal(bold(DICTS[lang][k]), bold(DICTS.pt[k]), `** in ${k}/${lang}`);
      assert.equal(br(DICTS[lang][k]), br(DICTS.pt[k]), `\\n in ${k}/${lang}`);
    }
  }
});

test("resolver: conta › dispositivo › en", () => {
  assert.equal(resolveLang({ account: "es", device: ["pt-BR"] }), "es");
  assert.equal(resolveLang({ account: null, device: ["pt-BR", "en-US"] }), "pt");
  assert.equal(resolveLang({ account: null, device: ["es-MX"] }), "es");
  assert.equal(resolveLang({ account: null, device: ["de-DE"] }), "en");
  assert.equal(resolveLang({ account: null, device: ["de", "es"] }), "es");
  assert.equal(resolveLang({ account: "xx", device: ["pt-BR"] }), "pt");
  assert.equal(resolveLang({ device: [] }), "en");
  assert.equal(matchLang("pt_BR"), "pt");
  assert.equal(matchLang("fr"), null);
});

test("t(): variables, plural and rich() escapes HTML", () => {
  assert.equal(fill("a {x} b", { x: 3 }), "a 3 b");
  assert.equal(t("pair.link.title", { host: "h.com" }, "es"), "¿Vincular con h.com?");
  assert.equal(t("confirm.title", { n: 1 }, "en"), "One request is waiting for you.");
  assert.equal(t("confirm.title", { n: 3 }, "es"), "3 solicitudes te esperan.");
  assert.equal(t("status.pending", { n: 2 }, "pt"), "**2 pedidos aguardam** a sua decisão.");
  assert.match(rich("pair.link.title", { host: "<b>x</b>" }), /&lt;b&gt;x&lt;\/b&gt;/);
});

test("Rust and TS use the same tool/outcome names", () => {
  const rs = readFileSync(new URL("./src-tauri/src/i18n.rs", import.meta.url), "utf8");
  for (const k of keys.filter((k) => k.startsWith("tool."))) {
    assert.ok(rs.includes(`"${k}"`), `${k} ausente no i18n.rs`);
    for (const [i, lang] of ["pt", "en", "es"].entries()) {
      void i; assert.ok(rs.includes(`"${DICTS[lang][k]}"`), `${k}/${lang} diverges from Rust`);
    }
  }
});
