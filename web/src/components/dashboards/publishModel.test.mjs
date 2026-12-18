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
