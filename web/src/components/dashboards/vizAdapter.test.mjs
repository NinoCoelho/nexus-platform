// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { normalizeViz } from "./vizAdapter.ts";

const real = {
  columns: [{ name: "mes", type: "VARCHAR" }, { name: "total", type: "HUGEINT" }],
  rows: [{ mes: "Out", total: 200 }, { mes: "Dez", total: 300 }, { mes: "Nov", total: 245 }],
  config: {},
};

test("config vazio: bar infere x e y_fields", () => {
  const n = normalizeViz(real, "bar");
  assert.equal(n.config.x_field, "mes");
  assert.deepEqual(n.config.y_fields, ["total"]);
  assert.equal(n.rows.length, 3);
  assert.deepEqual(n.columns.map((c) => c.name), ["mes", "total"]);
});

test("config explícito é preservado", () => {
  const n = normalizeViz({ ...real, config: { x_field: "total", y_field: "total" } }, "line");
  assert.equal(n.config.x_field, "total");
  assert.equal(n.config.y_fields, undefined);
});

test("colunas como string e linhas como arrays", () => {
  const n = normalizeViz({ columns: ["a", "b"], rows: [["x", 1], ["y", 2]] }, "bar");
  assert.deepEqual(n.rows[0], { a: "x", b: 1 });
  assert.equal(n.config.x_field, "a");
  assert.deepEqual(n.config.y_fields, ["b"]);
});

test("linhas vazias permanecem vazias", () => {
  const n = normalizeViz({ columns: real.columns, rows: [], config: {} }, "bar");
  assert.equal(n.rows.length, 0);
});

test("números como string viram number", () => {
  const n = normalizeViz({ columns: real.columns, rows: [{ mes: "A", total: "1200" }, { mes: "B", total: "5" }] }, "bar");
  assert.equal(n.rows[0].total, 1200);
  assert.deepEqual(n.config.y_fields, ["total"]);
});

test("pie/donut e kpi", () => {
  const p = normalizeViz(real, "pie");
  assert.deepEqual([p.config.x_field, p.config.y_field], ["mes", "total"]);
  assert.equal(normalizeViz(real, "donut").config.donut, true);
  assert.equal(normalizeViz(real, "kpi").config.y_field, "total");
});
