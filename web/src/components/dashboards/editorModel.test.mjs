// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as m from "./editorModel.ts";

const P = (x, y, w, h) => ({ x, y, w, h });

test("widgetsToLayout/toPositions: round trip e clamp nas 12 colunas", () => {
  const ws = [{ id: "a", ...P(0, 0, 6, 2) }, { id: "b", ...P(10, 3, 9, 2) }];
  const layout = m.widgetsToLayout(ws);
  assert.equal(layout[1].w, 2);
  assert.deepEqual(m.toPositions(layout).a, P(0, 0, 6, 2));
  assert.deepEqual(m.toPositions(layout).b, P(10, 3, 2, 2));
});

test("diffPositions only returns what changed and ignores unknown ids", () => {
  const base = { a: P(0, 0, 4, 2), b: P(4, 0, 4, 2) };
  const next = { a: P(0, 0, 4, 2), b: P(4, 2, 4, 3), z: P(0, 9, 1, 1) };
  assert.deepEqual(m.diffPositions(base, next), [{ id: "b", ...P(4, 2, 4, 3) }]);
  assert.deepEqual(m.diffPositions(base, base), []);
});

test("nudge: moves with clamp and resizes with Shift", () => {
  assert.deepEqual(m.nudge(P(0, 0, 4, 2), "ArrowLeft", false), P(0, 0, 4, 2));
  assert.deepEqual(m.nudge(P(8, 0, 4, 2), "ArrowRight", false), P(8, 0, 4, 2));
  assert.deepEqual(m.nudge(P(2, 1, 4, 2), "ArrowDown", false), P(2, 2, 4, 2));
  assert.deepEqual(m.nudge(P(2, 1, 4, 2), "ArrowRight", true), P(2, 1, 5, 2));
  assert.deepEqual(m.nudge(P(2, 1, 1, 1), "ArrowLeft", true), P(2, 1, 1, 1));
  assert.deepEqual(m.nudge(P(2, 1, 4, 2), "a", false), P(2, 1, 4, 2));
});

test("nextY: primeira linha livre", () => {
  assert.equal(m.nextY([]), 0);
  assert.equal(m.nextY([P(0, 0, 4, 3), P(4, 1, 4, 5)]), 6);
});

// Fake timers to test the debounce without waiting.
function fakeTimers() {
  const q = new Map();
  let id = 0;
  return {
    set: (fn) => { q.set(++id, fn); return id; },
    clear: (h) => { q.delete(h); },
    fire: () => { const fns = [...q.values()]; q.clear(); fns.forEach((f) => f()); },
    size: () => q.size,
  };
}

test("createLayoutSaver: debounce merges several changes into a single save", async () => {
  const timers = fakeTimers();
  const calls = [];
  const s = m.createLayoutSaver({ a: P(0, 0, 4, 2) }, {
    delay: 500, timers, save: async (p) => { calls.push(p); }, onRollback: () => assert.fail("sem rollback"),
  });
  s.push({ a: P(1, 0, 4, 2) });
  s.push({ a: P(2, 0, 4, 2) });
  assert.equal(timers.size(), 1);
  timers.fire();
  await s.flush();
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], [{ id: "a", ...P(2, 0, 4, 2) }]);
  assert.deepEqual(s.committed().a, P(2, 0, 4, 2));
});

test("createLayoutSaver: error rolls back to the last confirmed state", async () => {
  const timers = fakeTimers();
  let rolled = null;
  const s = m.createLayoutSaver({ a: P(0, 0, 4, 2) }, {
    delay: 10, timers, save: async () => { throw new Error("500"); },
    onRollback: (c, err) => { rolled = { c, msg: err.message }; },
  });
  s.push({ a: P(5, 5, 4, 2) });
  timers.fire();
  await s.flush();
  assert.deepEqual(rolled, { c: { a: P(0, 0, 4, 2) }, msg: "500" });
  assert.deepEqual(s.committed().a, P(0, 0, 4, 2));
});

test("createLayoutSaver: flush dispara sem esperar o timer; reset descarta pendente", async () => {
  const timers = fakeTimers();
  const calls = [];
  const s = m.createLayoutSaver({ a: P(0, 0, 4, 2) }, { delay: 999, timers, save: async (p) => { calls.push(p); }, onRollback: () => {} });
  s.push({ a: P(3, 0, 4, 2) });
  await s.flush();
  assert.equal(calls.length, 1);
  s.push({ a: P(7, 0, 4, 2) });
  s.reset({ a: P(1, 1, 1, 1) });
  timers.fire();
  await s.flush();
  assert.equal(calls.length, 1);
  assert.deepEqual(s.committed().a, P(1, 1, 1, 1));
});

test("validateDraft: caminho, tabelas e SELECT conforme o tipo", () => {
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("note") }), ["dashboards.editor.err.path"]);
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("note"), path: "a.md" }), []);
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("text") }), []);
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("calendar") }), []);
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("bar") }), ["dashboards.editor.err.tables", "dashboards.editor.err.query"]);
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("bar"), tables: ["t.csv"], query: "DROP TABLE x" }), ["dashboards.editor.err.select"]);
  assert.deepEqual(m.validateDraft({ ...m.emptyDraft("bar"), tables: ["t.csv"], query: " with x as (select 1) select * from x" }), []);
});

test("draftToPayload and draftFromWidget: round trip and config preservation", () => {
  const w = { id: "k", type: "kpi", source: { tables: ["v.csv"], query: "SELECT 1" }, config: { title: "Vendas", color: "red" }, ...P(0, 0, 3, 2) };
  const d = m.draftFromWidget(w);
  assert.deepEqual(d.tables, ["v.csv"]);
  const p = m.draftToPayload({ ...d, title: "" }, w.config);
  assert.equal(p.config.title, undefined);
  assert.equal(p.config.color, "red");
  assert.deepEqual(p.source, { tables: ["v.csv"], query: "SELECT 1" });
  assert.equal(m.draftToPayload({ ...m.emptyDraft("text"), text: "oi" }).source, null);
  const nw = m.newWidgetPayload({ ...m.emptyDraft("note"), path: "n.md" }, [P(0, 0, 4, 3)]);
  assert.equal(nw.y, 3);
  assert.equal(nw.source, "n.md");
  assert.equal("source" in m.newWidgetPayload(m.emptyDraft("text"), []), false);
});

test("validateAccess: restricted requires group or user; accessBody clears lists outside restricted", () => {
  assert.deepEqual(m.validateAccess({ mode: "restricted", groups: [], users: [] }), ["dashboards.publish.err.restricted"]);
  assert.deepEqual(m.validateAccess({ mode: "restricted", groups: ["g"], users: [] }), []);
  assert.deepEqual(m.validateAccess({ mode: "public", groups: [], users: [] }), []);
  assert.deepEqual(m.accessBody({ mode: "public", groups: ["g"], users: ["u"] }), { mode: "public", groups: [], users: [] });
});

test("publishErrorKey: 403/502 mapeados; desconhecido usa a mensagem do servidor", () => {
  assert.equal(m.publishErrorKey(403, "feature_disabled:can_dashboards"), "dashboards.publish.err.disabled");
  assert.equal(m.publishErrorKey(502, { code: "slug_taken" }), "dashboards.publish.err.slug");
  assert.equal(m.publishErrorKey(502, { code: "feature_disabled" }), "dashboards.publish.err.disabled");
  assert.equal(m.publishErrorKey(502, { code: "x" }), "dashboards.publish.err.gateway");
  assert.equal(m.publishErrorKey(500, "boom"), null);
});

test("dashboardUrl: fixed address, TV mode", () => {
  assert.equal(m.dashboardUrl("https://x.io/", "vendas-ab12cd"), "https://x.io/d/vendas-ab12cd");
  assert.equal(m.dashboardUrl("https://x.io", "a", true), "https://x.io/d/a?tv=1");
});

test("slides/note: draft <-> payload preserva config existente e limpa chaves do outro tipo", () => {
  const w = { id: "w", type: "slides", source: "a.md", x: 0, y: 0, w: 6, h: 5, config: { title: "T", refresh: "1m", interval: 20, speed: 1.5, max_level: 2, include_intro: false, grouping: "per_heading", extra: 1 } };
  const d = m.draftFromWidget(w);
  assert.deepEqual([d.interval, d.speed, d.maxLevel, d.includeIntro, d.grouping, d.targetWords], ["20", 1.5, 2, false, "per_heading", 120]);
  const p = m.draftToPayload({ ...d, interval: "manual" }, w.config);
  assert.deepEqual(p.config, { title: "T", refresh: "1m", interval: "manual", speed: 1.5, max_level: 2, include_intro: false, grouping: "per_heading", extra: 1 });
  const note = m.draftToPayload({ ...d, type: "note", section: "A > B", includeChildren: false }, w.config);
  assert.deepEqual(note.config, { title: "T", refresh: "1m", extra: 1, section: "A > B", include_children: false });
  const whole = m.draftToPayload({ ...d, type: "note", section: "" }, note.config);
  assert.equal("section" in whole.config || "include_children" in whole.config, false);
});

test("validateDraft: slides validates interval, speed and level", () => {
  const ok = { ...m.emptyDraft("slides"), path: "a.md" };
  assert.deepEqual(m.validateDraft(ok), []);
  assert.deepEqual(m.validateDraft({ ...ok, interval: "3", speed: 3, maxLevel: 7 }).sort(),
    ["dashboards.editor.err.interval", "dashboards.editor.err.maxLevel", "dashboards.editor.err.speed"]);
  assert.deepEqual(m.newWidgetPayload(ok, []).config.interval, "auto");
  assert.deepEqual(m.validateDraft({ ...ok, targetWords: 20 }), ["dashboards.editor.err.targetWords"]);
  assert.deepEqual(m.validateDraft({ ...ok, targetWords: 401 }), ["dashboards.editor.err.targetWords"]);
  assert.deepEqual(m.validateDraft({ ...ok, grouping: "per_heading", targetWords: 20 }), []);
  const a = m.draftToPayload({ ...ok, targetWords: 200 }, { target_words: 50 });
  assert.deepEqual([a.config.grouping, a.config.target_words], ["auto", 200]);
  const b = m.draftToPayload({ ...ok, grouping: "per_heading" }, { target_words: 50 });
  assert.deepEqual([b.config.grouping, "target_words" in b.config], ["per_heading", false]);
});
