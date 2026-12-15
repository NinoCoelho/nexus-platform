// Testes do núcleo de i18n (node:test). Empacota o TS com esbuild num arquivo temporário.
import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "esbuild";

const dir = mkdtempSync(join(tmpdir(), "nxp-i18n-"));
const entry = new URL("../src/i18n/index.ts", import.meta.url).pathname;
const resolveEntry = new URL("../src/i18n/resolve.ts", import.meta.url).pathname;
const out = (n) => join(dir, n);
await build({ entryPoints: [entry], bundle: true, format: "esm", platform: "node", outfile: out("i18n.mjs"), logLevel: "silent" });
await build({ entryPoints: [resolveEntry], bundle: true, format: "esm", platform: "node", outfile: out("resolve.mjs"), logLevel: "silent" });
const R = await import(pathToFileURL(out("resolve.mjs")).href);
const I = await import(pathToFileURL(out("i18n.mjs")).href);

test("matchLang: subtag primário, tolera região e _", () => {
  assert.equal(R.matchLang("pt-BR"), "pt");
  assert.equal(R.matchLang("en-GB"), "en");
  assert.equal(R.matchLang("es_MX"), "es");
  assert.equal(R.matchLang("de-DE"), null);
  assert.equal(R.matchLang(""), null);
});

test("detectBrowserLang: primeiro suportado; senão inglês", () => {
  assert.equal(R.detectBrowserLang(["de-DE", "es-AR", "en"]), "es");
  assert.equal(R.detectBrowserLang(["fr", "de"]), "en");
  assert.equal(R.detectBrowserLang([]), "en");
});

test("resolveLang: conta › guardado › navegador; desligado = pt", () => {
  const b = ["en-US"];
  assert.equal(R.resolveLang({ enabled: true, account: "es", stored: "pt", browser: b }), "es");
  assert.equal(R.resolveLang({ enabled: true, account: null, stored: "pt", browser: b }), "pt");
  assert.equal(R.resolveLang({ enabled: true, account: null, stored: null, browser: ["de"] }), "en");
  assert.equal(R.resolveLang({ enabled: false, account: "en", browser: b }), "pt");
  assert.equal(R.resolveLang({ enabled: true, account: "xx", stored: null, browser: ["pt-PT"] }), "pt");
});

test("t: idioma, fallback para en/pt, chave ausente, variáveis, listas", () => {
  I.applyAccountLanguage("pt");
  // com o flag desligado, o idioma efetivo é sempre pt (pré-visualização é opt-in)
  assert.equal(I.getLang(), "pt");
  assert.equal(I.t("chat.reasoning"), "Raciocínio");
  assert.equal(I.t("nao.existe"), "nao.existe");
  assert.deepEqual(I.tList("nao.existe"), []);
  assert.equal(I.t("chat.hint.full", { domain: "código", tier: "x" }), "Entendi: código — x");
  assert.ok(I.tList("chat.live.thinking").length >= 5);
  assert.equal(I.tList("chat.live.tool.default", { name: "foo" })[0], "Executando foo");
});

test("formatação segue o idioma corrente", () => {
  assert.match(I.fmtNumber(1234.5), /1\.234,5/); // pt-BR
  assert.equal(I.fmtBytes(1536), "1,5 KB");
});

test("com o i18n ligado: en/es, fallback e plural", () => {
  I._setEnabledForTests(true);
  try {
    I.applyAccountLanguage("en");
    assert.equal(I.getLang(), "en");
    assert.equal(I.t("chat.reasoning"), "Reasoning");
    I.applyAccountLanguage("es");
    assert.equal(I.t("chat.reasoning"), "Razonamiento");
    assert.match(I.fmtNumber(1234.5), /1234,5|1\.234,5/);
    // chave só em pt: en/es caem para pt
    I.__DICTS.pt["x.only_pt"] = "só pt";
    assert.equal(I.t("x.only_pt"), "só pt");
    // plural por Intl.PluralRules
    I.__DICTS.en["x.files_one"] = "{n} file";
    I.__DICTS.en["x.files_other"] = "{n} files";
    I.applyAccountLanguage("en");
    assert.equal(I.t("x.files", { n: 1 }), "1 file");
    assert.equal(I.t("x.files", { n: 3 }), "3 files");
    assert.equal(I.t("x.files", { n: 0 }), "0 files");
    // navegador sem preferência salva → conta null segue o navegador (Node: en-US)
    I.applyAccountLanguage(null);
    assert.ok(["pt", "en", "es"].includes(I.getLang()));
    // idioma não suportado na conta é ignorado
    I.applyAccountLanguage("de");
    assert.ok(["pt", "en", "es"].includes(I.getLang()));
  } finally {
    I._setEnabledForTests(null);
    I.applyAccountLanguage("pt");
  }
});
