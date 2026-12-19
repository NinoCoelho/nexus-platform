// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as r from "./refreshModel.ts";
import { draftFromWidget, draftToPayload, emptyDraft } from "./editorModel.ts";

test("normDashboardRefresh: missing or invalid becomes off", () => {
  assert.equal(r.normDashboardRefresh(undefined), "off");
  assert.equal(r.normDashboardRefresh("2m"), "off");
  assert.equal(r.normDashboardRefresh("5m"), "5m");
});

test("widgetRefreshOf/effectiveRefresh: inheritance", () => {
  assert.equal(r.widgetRefreshOf({}), "inherit");
  assert.equal(r.widgetRefreshOf({ refresh: "inherit" }), "inherit");
  assert.equal(r.widgetRefreshOf({ refresh: "xx" }), "inherit");
  assert.equal(r.widgetRefreshOf({ refresh: "1h" }), "1h");
  assert.equal(r.effectiveRefresh("inherit", "5m"), "5m");
  assert.equal(r.effectiveRefresh("off", "5m"), "off");
  assert.equal(r.effectiveRefresh("30s", "off"), "30s");
});

test("applyWidgetRefresh: inherit remove a chave e preserva o resto", () => {
  assert.deepEqual(r.applyWidgetRefresh({ title: "a", refresh: "1m" }, "inherit"), { title: "a" });
  assert.deepEqual(r.applyWidgetRefresh({ title: "a" }, "15m"), { title: "a", refresh: "15m" });
  assert.deepEqual(r.applyWidgetRefresh({ title: "a" }, "off"), { title: "a", refresh: "off" });
});

test("draft: round trip do refresh e merge de config existente", () => {
  const w = { id: "w", type: "text", x: 0, y: 0, w: 1, h: 1, config: { title: "T", color: "red", refresh: "5m" } };
  const d = draftFromWidget(w);
  assert.equal(d.refresh, "5m");
  assert.equal(emptyDraft().refresh, "inherit");
  const p = draftToPayload({ ...d, refresh: "inherit" }, w.config);
  assert.deepEqual(p.config, { title: "T", color: "red" });
  assert.equal(draftToPayload(d, w.config).config.refresh, "5m");
  assert.equal(draftToPayload(emptyDraft("text")).config.refresh, undefined);
});

test("refreshKey", () => assert.equal(r.refreshKey("30s"), "dashboards.refresh.v.30s"));
