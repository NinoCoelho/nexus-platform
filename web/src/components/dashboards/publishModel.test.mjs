// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { suggestDashboardTitle } from "./publishModel.ts";

test("suggestDashboardTitle: usa o título do widget", () => {
  assert.equal(suggestDashboardTitle("  Receita por mês ", "Apps/vendas"), "Receita por mês");
});
test("suggestDashboardTitle: cai para a última pasta do app", () => {
  assert.equal(suggestDashboardTitle("", "Apps/vendas"), "vendas");
  assert.equal(suggestDashboardTitle(null, "Apps/vendas/"), "vendas");
});
test("suggestDashboardTitle: limita a 80 e tolera vazio", () => {
  assert.equal(suggestDashboardTitle("x".repeat(100), "a").length, 80);
  assert.equal(suggestDashboardTitle(undefined, ""), "");
});

import { mdPublishDraft, mdPublishPayload, mdPublishReady, mdBaseName } from "./publishModel.ts";

test("md -> widget: inteiro, trecho e slideshow", () => {
  assert.equal(mdBaseName("a/b/Plano.md"), "Plano");
  const whole = mdPublishPayload(mdPublishDraft("whole", "a/Plano.md"), [{ x: 0, y: 0, w: 4, h: 3 }]);
  assert.deepEqual([whole.type, whole.source, whole.y, whole.config.section], ["note", "a/Plano.md", 3, undefined]);
  const sec = mdPublishPayload(mdPublishDraft("section", "a/Plano.md", "1 abc > 1.1 def", "1.1 def", false), []);
  assert.deepEqual([sec.config.section, sec.config.include_children, sec.config.title], ["1 abc > 1.1 def", false, "1.1 def"]);
  const sl = mdPublishPayload(mdPublishDraft("slides", "a/Plano.md"), []);
  assert.deepEqual([sl.type, sl.config.interval, sl.config.max_level], ["slides", "auto", 6]);
  assert.equal(mdPublishReady("section", ""), false);
  assert.equal(mdPublishReady("slides", ""), true);
});

test("sectionTitleOf", async () => {
  const { sectionTitleOf } = await import("./publishModel.ts");
  assert.equal(sectionTitleOf("1 abc > Notas#2"), "Notas");
  assert.equal(sectionTitleOf("Solo"), "Solo");
});
