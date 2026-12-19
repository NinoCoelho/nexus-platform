// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { suggestDashboardTitle } from "./publishModel.ts";

test("suggestDashboardTitle: uses the widget title", () => {
  assert.equal(suggestDashboardTitle("  Revenue per month ", "Apps/sales"), "Revenue per month");
});
test("suggestDashboardTitle: falls back to the last app folder", () => {
  assert.equal(suggestDashboardTitle("", "Apps/sales"), "sales");
  assert.equal(suggestDashboardTitle(null, "Apps/sales/"), "sales");
});
test("suggestDashboardTitle: caps at 80 and tolerates empty", () => {
  assert.equal(suggestDashboardTitle("x".repeat(100), "a").length, 80);
  assert.equal(suggestDashboardTitle(undefined, ""), "");
});

import { mdPublishDraft, mdPublishPayload, mdPublishReady, mdBaseName } from "./publishModel.ts";

test("md -> widget: whole, section and slideshow", () => {
  assert.equal(mdBaseName("a/b/Plan.md"), "Plan");
  const whole = mdPublishPayload(mdPublishDraft("whole", "a/Plan.md"), [{ x: 0, y: 0, w: 4, h: 3 }]);
  assert.deepEqual([whole.type, whole.source, whole.y, whole.config.section], ["note", "a/Plan.md", 3, undefined]);
  const sec = mdPublishPayload(mdPublishDraft("section", "a/Plan.md", "1 abc > 1.1 def", "1.1 def", false), []);
  assert.deepEqual([sec.config.section, sec.config.include_children, sec.config.title], ["1 abc > 1.1 def", false, "1.1 def"]);
  const sl = mdPublishPayload(mdPublishDraft("slides", "a/Plan.md"), []);
  assert.deepEqual([sl.type, sl.config.interval, sl.config.max_level], ["slides", "auto", 6]);
  assert.equal(mdPublishReady("section", ""), false);
  assert.equal(mdPublishReady("slides", ""), true);
});

test("sectionTitleOf", async () => {
  const { sectionTitleOf } = await import("./publishModel.ts");
  assert.equal(sectionTitleOf("1 abc > Notes#2"), "Notes");
  assert.equal(sectionTitleOf("Solo"), "Solo");
});
