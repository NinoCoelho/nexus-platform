// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as m from "./model.ts";

test("sortWidgets ordena por y, x, id sem mutar a entrada", () => {
  const ws = [
    { id: "d", x: 0, y: 2 }, { id: "c", x: 6, y: 0 }, { id: "a", x: 0, y: 0 }, { id: "b", x: 0, y: 0 },
  ];
  assert.deepEqual(m.sortWidgets(ws).map((w) => w.id), ["a", "b", "c", "d"]);
  assert.equal(ws[0].id, "d");
});

test("gridPlacement: linhas 1-based e clamp nas 12 colunas", () => {
  assert.deepEqual(m.gridPlacement({ x: 0, y: 0, w: 6, h: 3 }), { col: "1 / span 6", row: "1 / span 3", x: 0, y: 0, w: 6, h: 3 });
  assert.equal(m.gridPlacement({ x: 10, y: 1, w: 6, h: 2 }).col, "11 / span 2");
  assert.equal(m.gridPlacement({ x: 99, y: 0, w: 0, h: 0 }).col, "12 / span 1");
  assert.equal(m.gridPlacement({ x: -3, y: -1, w: NaN, h: NaN }).row, "1 / span 1");
});

test("formatStamp: dd/MM/yyyy HH:mm no fuso pedido", () => {
  assert.equal(m.formatStamp("2026-12-18T17:32:00Z", "America/Sao_Paulo"), "18/12/2026 14:32");
  assert.equal(m.formatStamp("2026-01-05T00:05:00+00:00", "UTC"), "05/01/2026 00:05");
  assert.equal(m.formatStamp("lixo"), "");
  assert.equal(m.formatStamp(null), "");
});

test("isStale: only past 24h", () => {
  const now = Date.parse("2026-12-18T12:00:00Z");
  assert.equal(m.isStale("2026-12-17T12:00:01Z", now), false);
  assert.equal(m.isStale("2026-12-17T11:59:59Z", now), true);
  assert.equal(m.isStale("invalido", now), false);
  assert.equal(m.isStale("2026-12-18T10:00:00Z", now, 3600_000), true);
});

test("versionChanged", () => {
  assert.equal(m.versionChanged(3, 3), false);
  assert.equal(m.versionChanged(3, "3"), false);
  assert.equal(m.versionChanged(3, 4), true);
  assert.equal(m.versionChanged(null, 1), true);
  assert.equal(m.versionChanged(3, undefined), false);
});

test("dashboardSlug", () => {
  assert.equal(m.dashboardSlug("/d/vendas-a1b2c3"), "vendas-a1b2c3");
  assert.equal(m.dashboardSlug("/d/vendas-a1b2c3/"), "vendas-a1b2c3");
  assert.equal(m.dashboardSlug("/d/"), null);
  assert.equal(m.dashboardSlug("/d/a/b"), null);
  assert.equal(m.dashboardSlug("/apps"), null);
});

test("safeFontUrl accepts only https", () => {
  assert.equal(m.safeFontUrl("http://x"), null);
  assert.equal(m.safeFontUrl(null), null);
  assert.equal(m.safeFontUrl("https://fonts.x/css"), "https://fonts.x/css");
});
