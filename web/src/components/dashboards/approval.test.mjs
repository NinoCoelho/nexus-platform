// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as a from "./approval.ts";
import { shouldShowKpiLabel } from "../apps/widgets/viz/kpiLabel.ts";

test("derivePendingApproval: ausente/null/formato inválido não quebra", () => {
  for (const s of [undefined, null, {}, { pending_approval: null }, { pending_approval: "x" }, { pending_approval: [] }, "oi"])
    assert.equal(a.derivePendingApproval(s), null);
});

test("derivePendingApproval: lê motivo, modo e (opcional) o que mudou", () => {
  const p = a.derivePendingApproval({ status: "ok", pending_approval: { reason: " tornar público ", requested_mode: "public" } });
  assert.deepEqual(p, { reason: "tornar público", requestedMode: "public", changedWidgets: [], changedFiles: [] });
  const q = a.derivePendingApproval({ pending_approval: { reason: "fontes", requested_mode: 3, changed_widgets: ["w1", 2], files: ["a.csv"] } });
  assert.equal(q.requestedMode, null);
  assert.deepEqual(q.changedWidgets, ["w1", "2"]);
  assert.deepEqual(q.changedFiles, ["a.csv"]);
});

test("listItemPending: campo direto ou dentro de publish_status", () => {
  assert.equal(a.listItemPending({ id: "x" }), false);
  assert.equal(a.listItemPending({ pending_approval: { reason: "r" } }), true);
  assert.equal(a.listItemPending({ publish_status: { pending_approval: { reason: "r" } } }), true);
  assert.equal(a.listItemPending(null), false);
});

test("validateTitle: apara, recusa vazio e acima de 80", () => {
  assert.deepEqual(a.validateTitle("  Vendas  "), { ok: true, title: "Vendas" });
  assert.deepEqual(a.validateTitle("   "), { ok: false, error: "empty" });
  assert.equal(a.validateTitle("x".repeat(80)).ok, true);
  assert.deepEqual(a.validateTitle("x".repeat(81)), { ok: false, error: "tooLong" });
});

test("applyRenamed: troca o título e mantém o slug (endereço fixo)", () => {
  const doc = { id: "d1", title: "Antigo", slug: "k3j9-vendas" };
  assert.deepEqual(a.applyRenamed(doc, { title: "Novo", slug: "outro" }), { id: "d1", title: "Novo", slug: "k3j9-vendas" });
  assert.equal(a.applyRenamed(doc, {}).title, "Antigo");
  assert.equal(a.applyRenamed(doc, null).slug, "k3j9-vendas");
});

test("shouldShowKpiLabel: só mostra se diferente do título (ou da coluna humanizada)", () => {
  assert.equal(shouldShowKpiLabel("Total de vendas", "Total de vendas"), false);
  assert.equal(shouldShowKpiLabel("  total DE vendas ", "Total de Vendas"), false);
  assert.equal(shouldShowKpiLabel("total_vendas", "Total Vendas"), false);
  assert.equal(shouldShowKpiLabel("receita_total", "Total de vendas"), true);
  assert.equal(shouldShowKpiLabel("Mês atual", "Receita"), true);
  assert.equal(shouldShowKpiLabel("", "Receita"), false);
  assert.equal(shouldShowKpiLabel("Receita", undefined), true);
  assert.equal(shouldShowKpiLabel("Média diária", "Media diaria"), false);
});
