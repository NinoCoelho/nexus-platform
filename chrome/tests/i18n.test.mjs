// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// i18n da extensão: paridade de chaves/placeholders entre pt/en/es (painel e
// _locales), resolução de idioma (conta › navegador › en) e uso de t().
// Roda com:  node chrome/tests/i18n.test.mjs chrome
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const ROOT = path.resolve(process.argv[2] || "chrome");
const i18n = await import(pathToFileURL(path.join(ROOT, "lib/i18n.js")).href);
const { DICTS, LANGS, t, setLang, getLang, resolveLang, matchLang, detectBrowserLang } = i18n;

const placeholders = (s) => [...String(s).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",");

test("pt/en/es têm exatamente as mesmas chaves", () => {
  const base = Object.keys(DICTS.pt).sort();
  for (const l of ["en", "es"]) {
    assert.deepEqual(Object.keys(DICTS[l]).sort(), base, `chaves de ${l} divergem de pt`);
  }
  assert.ok(base.length > 150, "dicionário suspeitamente pequeno");
});

test("mesmos {placeholders} em todos os idiomas, nenhum texto vazio", () => {
  for (const [key, pt] of Object.entries(DICTS.pt)) {
    for (const l of ["en", "es"]) {
      assert.equal(placeholders(DICTS[l][key]), placeholders(pt), `${l}:${key}`);
    }
    for (const l of LANGS) assert.ok(String(DICTS[l][key]).length > 0, `${l}:${key} vazio`);
  }
});

test("chaves plurais vêm em par (_one/_other) em todos os idiomas", () => {
  for (const l of LANGS) {
    for (const k of Object.keys(DICTS[l])) {
      if (k.endsWith("_one")) assert.ok(DICTS[l][k.replace(/_one$/, "_other")], `${l}:${k} sem _other`);
    }
  }
});

test("toda chave usada no código (t(\"…\") e data-i18n*) existe no dicionário", () => {
  const files = ["panel.js", "panel.html", "bots-ui.js", "lib/client.js", "lib/config.js", "lib/policy.js"];
  const used = new Set();
  let literals = "";
  for (const f of files) {
    const src = fs.readFileSync(path.join(ROOT, f), "utf8");
    literals += src;
    for (const m of src.matchAll(/\bt\(\s*"([a-zA-Z0-9_.]+)"/g)) used.add(m[1]);
    for (const m of src.matchAll(/data-i18n[a-z-]*="([a-zA-Z0-9_.]+)"/g)) used.add(m[1]);
  }
  // chaves guardadas em dados e passadas depois a t(meta.label)
  for (const k of ["vp.plugin.kanban", "vp.plugin.table", "vp.plugin.calendar"]) used.add(k);
  const has = (k) => k in DICTS.pt || `${k}_other` in DICTS.pt;
  const missing = [...used].filter((k) => !has(k));
  assert.deepEqual(missing, []);
  const all = new Set(Object.keys(DICTS.pt).map((k) => k.replace(/_(one|other)$/, "")));
  // vale também a chave citada como literal (ex.: t(cond ? "a.x" : "a.y"))
  const unused = [...all].filter((k) => !used.has(k) && !literals.includes(`"${k}"`));
  assert.deepEqual(unused, [], "chaves no dicionário que nenhum código usa");
});

test("_locales: mesmas chaves e placeholders; manifesto aponta para elas", () => {
  const dirs = { pt: "pt_BR", en: "en", es: "es" };
  const msgs = Object.fromEntries(
    Object.entries(dirs).map(([l, d]) => [l, JSON.parse(fs.readFileSync(path.join(ROOT, "_locales", d, "messages.json"), "utf8"))]),
  );
  const base = Object.keys(msgs.pt).sort();
  for (const l of ["en", "es"]) assert.deepEqual(Object.keys(msgs[l]).sort(), base);
  for (const k of base) for (const l of LANGS) assert.ok(msgs[l][k].message.length > 0, `${l}:${k}`);
  const manifest = JSON.parse(fs.readFileSync(path.join(ROOT, "manifest.json"), "utf8"));
  assert.equal(manifest.default_locale, "en");
  const refs = JSON.stringify(manifest).match(/__MSG_(\w+)__/g).map((s) => s.slice(6, -2));
  for (const r of refs) assert.ok(r in msgs.pt, `manifest referencia ${r} ausente em _locales`);
  // todo texto do service worker (swText("…")) existe
  const sw = fs.readFileSync(path.join(ROOT, "service-worker.js"), "utf8");
  const swKeys = [...sw.matchAll(/(?:swText\(|title: |\[\s*"nexus-[a-z]+",\s*)"((?:menu|badge|seed)\w+)"/g)].map((m) => m[1]);
  assert.ok(swKeys.length >= 8);
  for (const k of swKeys) assert.ok(k in msgs.pt, `service-worker usa ${k} ausente em _locales`);
});

test("resolveLang: conta › navegador › inglês", () => {
  assert.equal(resolveLang({ account: "pt", browser: ["en-US"] }), "pt");
  assert.equal(resolveLang({ account: "es", browser: ["pt-BR"] }), "es");
  // conta null = seguir o dispositivo
  assert.equal(resolveLang({ account: null, browser: ["pt-BR"] }), "pt");
  assert.equal(resolveLang({ account: null, browser: ["es-MX"] }), "es");
  assert.equal(resolveLang({ account: null, browser: ["de", "es-AR"] }), "es"); // primeiro suportado
  assert.equal(resolveLang({ account: null, browser: ["de"] }), "en");
  assert.equal(resolveLang({ browser: [] }), "en");
  // conta com idioma não suportado cai para o navegador
  assert.equal(resolveLang({ account: "fr", browser: ["pt-BR"] }), "pt");
  // espelho guardado vale antes do login e perde para a conta
  assert.equal(resolveLang({ stored: "es", browser: ["en"] }), "es");
  assert.equal(resolveLang({ account: "pt", stored: "es", browser: ["en"] }), "pt");
});

test("matchLang / detectBrowserLang", () => {
  assert.equal(matchLang("pt-BR"), "pt");
  assert.equal(matchLang("es_MX"), "es");
  assert.equal(matchLang("EN-us"), "en");
  assert.equal(matchLang("de"), null);
  assert.equal(matchLang(null), null);
  assert.equal(detectBrowserLang(["zh-CN", "fr"]), "en");
});

test("initLang / applyAccountLanguage: espelho em storage, null volta ao navegador", async () => {
  const mem = {};
  const storage = {
    get: async (k) => ({ [k]: mem[k] }),
    set: async (o) => Object.assign(mem, o),
    remove: async (k) => { delete mem[k]; },
  };
  const saved = globalThis.navigator;
  Object.defineProperty(globalThis, "navigator", { value: { languages: ["es-MX"], language: "es-MX" }, configurable: true });
  try {
    await i18n.initLang(storage);
    assert.equal(getLang(), "es"); // sem conta: navegador
    assert.equal(await i18n.applyAccountLanguage(storage, "en"), true);
    assert.equal(getLang(), "en");
    assert.equal(mem.nxLang, "en");
    await i18n.initLang(storage); // próximo painel: abre já na língua da conta
    assert.equal(getLang(), "en");
    await i18n.applyAccountLanguage(storage, null); // conta "automático"
    assert.equal(getLang(), "es");
    assert.equal("nxLang" in mem, false);
  } finally {
    Object.defineProperty(globalThis, "navigator", { value: saved, configurable: true });
    setLang("pt");
  }
});

test("t(): variáveis, plural, fallback para en/pt e chave ausente", () => {
  setLang("en");
  assert.equal(t("status.error", { detail: "x" }), "Error: x");
  assert.equal(t("act.done", { n: 1 }), "Done — 1 action");
  assert.equal(t("act.done", { n: 3 }), "Done — 3 actions");
  setLang("pt");
  assert.equal(t("act.done", { n: 1 }), "Concluído — 1 ação");
  assert.equal(t("act.done", { n: 2 }), "Concluído — 2 ações");
  setLang("es");
  assert.equal(t("cx.submit.code"), "Conectar");
  assert.equal(t("hdr.groupBadge", { n: 2 }), "Grupo · 2 pestañas");
  assert.equal(t("chave.que.nao.existe"), "chave.que.nao.existe");
  setLang("de"); // idioma desconhecido → en
  assert.equal(getLang(), "en");
  setLang("pt");
});

test("glossário: formas fixas do produto nos três idiomas", () => {
  assert.match(DICTS.pt["acct.logout"], /Sair/);
  assert.match(DICTS.en["acct.logout"], /Sign out/);
  assert.match(DICTS.es["acct.logout"], /Cerrar sesión/);
  assert.match(DICTS.es["cx.submit.code"], /Conectar/);
  assert.match(DICTS.en["common.retry"], /Try again/);
  assert.match(DICTS.es["common.retry"], /Reintentar/);
});

test("service worker: swResolveLang dá o mesmo resultado que resolveLang", async () => {
  const vm = await import("node:vm");
  const sw = fs.readFileSync(path.join(ROOT, "service-worker.js"), "utf8");
  const grab = (re) => { const m = sw.match(re); assert.ok(m, `${re} não encontrado`); return m[0]; };
  const code = [
    grab(/const SW_LOCALE_DIRS = \{[^}]*\};/),
    grab(/function swMatchLang\(tag\) \{[\s\S]*?\n\}\n/),
    grab(/function swResolveLang\(stored, browser\) \{[\s\S]*?\n\}\n/),
  ].join("\n");
  const sb = vm.createContext({});
  vm.runInContext(code + "\nthis.swResolveLang = swResolveLang;", sb);
  const cases = [
    [null, ["pt-BR"]], [null, ["es-MX"]], [null, ["de"]], [null, []], ["es", ["pt"]],
    ["", ["pt-BR"]], ["fr", ["es"]], [null, ["de", "es-AR"]], ["en", ["pt-BR"]],
  ];
  for (const [stored, browser] of cases) {
    assert.equal(sb.swResolveLang(stored, browser), resolveLang({ stored, browser }), JSON.stringify([stored, browser]));
  }
});
