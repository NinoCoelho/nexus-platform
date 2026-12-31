// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import * as cron from "./cron.ts";
import * as cond from "./condition.ts";
import * as sch from "./schema.ts";
import * as vars from "./variables.ts";
import * as ag from "./agentSession.ts";

test("cron: presets build and parse back", () => {
  const specs = [
    { mode: "minutes", n: 15 }, { mode: "hourly", minute: 5 }, { mode: "daily", hour: 9, minute: 30 },
    { mode: "weekdays", hour: 8, minute: 0 }, { mode: "weekly", days: [1, 3], hour: 7, minute: 15 },
    { mode: "monthly", day: 1, hour: 6, minute: 0 },
  ];
  for (const s of specs) {
    const str = cron.buildSchedule(s, "America/Sao_Paulo");
    const back = cron.parseSchedule(str);
    assert.deepEqual(back.spec, s, str);
    assert.equal(back.tz, "America/Sao_Paulo");
  }
  assert.equal(cron.buildSchedule({ mode: "minutes", n: 1 }), "* * * * *");
  assert.equal(cron.parseSchedule("09:30").spec.mode, "daily");
  assert.equal(cron.parseSchedule("@daily").spec.mode, "daily");
  assert.equal(cron.parseSchedule("every 10 minutes").spec.n, 10);
  assert.equal(cron.parseSchedule("0 9 * 1 *").spec.mode, "custom");
  assert.equal(cron.parseSchedule("7 8 * * 0,7").spec.days.length, 1); // 0 and 7 are both Sunday
});

test("cron: next runs, default timezone is UTC and zones are honoured", () => {
  const from = new Date("2026-01-01T00:00:00Z"); // a Thursday
  const d = cron.nextRuns("30 9 * * *", 3, from).map((x) => x.toISOString());
  assert.deepEqual(d, ["2026-01-01T09:30:00.000Z", "2026-01-02T09:30:00.000Z", "2026-01-03T09:30:00.000Z"]);
  const wk = cron.nextRuns("0 8 * * 1-5", 3, from).map((x) => x.toISOString().slice(0, 10));
  assert.deepEqual(wk, ["2026-01-01", "2026-01-02", "2026-01-05"]); // skips the weekend
  const sp = cron.nextRuns("0 9 * * * America/Sao_Paulo", 1, from)[0].toISOString();
  assert.equal(sp, "2026-01-01T12:00:00.000Z"); // 09:00 at UTC-3
  assert.equal(cron.nextRuns("*/15 * * * *", 2, from)[1].toISOString(), "2026-01-01T00:30:00.000Z");
  assert.equal(cron.nextRuns("0 0 1 * *", 2, from)[0].toISOString(), "2026-02-01T00:00:00.000Z"); // strictly after `from`
  assert.equal(cron.nextRuns("nonsense", 3, from), null);
  assert.equal(cron.nextRuns("61 * * * *", 3, from), null);
});

test("condition: rows <-> expression round trip", () => {
  const c = { join: "and", rows: [
    { path: "payload.outputs.a.choice", op: "eq", value: "urgent" },
    { path: "payload.outputs.a.count", op: "gte", value: "3" },
    { path: "trigger.event.title", op: "contains", value: "it's" },
    { path: "payload.outputs.b.result", op: "not_empty", value: "" },
  ] };
  const e = cond.toExpression(c);
  assert.equal(e, "payload.outputs.a.choice == 'urgent' and payload.outputs.a.count >= 3 and 'it\\'s' in trigger.event.title and payload.outputs.b.result is not null");
  assert.deepEqual(cond.fromExpression(e), c);
  assert.deepEqual(cond.fromExpression(""), { join: "and", rows: [] });
  assert.equal(cond.fromExpression("a == 1 or b == 2 and c == 3"), null);
  assert.equal(cond.fromExpression("(payload.x == 1)"), null);
  assert.equal(cond.fromExpression("len(payload.x) > 1"), null);
  assert.deepEqual(cond.fromExpression("payload.a.b == 'x and y' or payload.a.c is null").join, "or");
  assert.equal(cond.toExpression({ join: "or", rows: [{ path: "bad path", op: "eq", value: "1" }] }), "");
  // a row without a value yet is not part of the condition (no accidental `== ''`)
  assert.equal(cond.toExpression({ join: "and", rows: [{ path: "payload.a.b", op: "eq", value: "" }, { path: "payload.a.c", op: "empty", value: "" }] }), "payload.a.c is null");
});

test("schema: kinds, coercion, prune and required", () => {
  assert.equal(sch.kindOf({ type: "boolean" }), "boolean");
  assert.equal(sch.kindOf({ type: "string", enum: ["a"] }), "enum");
  assert.equal(sch.kindOf({ type: "array", items: { type: "string" } }), "list");
  assert.equal(sch.kindOf({ type: "array", items: { type: "object" } }), "json");
  assert.equal(sch.kindOf({ oneOf: [{}, {}] }), "json");
  assert.equal(sch.kindOf({ type: "string", "x-widget": "cron" }), "widget");
  assert.equal(sch.kindOf({ type: "object", properties: { a: { type: "string" } } }), "object");
  assert.equal(sch.coerceNumber("12"), 12);
  assert.equal(sch.coerceNumber("${trigger.event.n}"), "${trigger.event.n}");
  assert.equal(sch.coerceNumber("  "), undefined);
  const s = { type: "object", required: ["path"], properties: { path: { type: "string" }, tags: { type: "array" } } };
  assert.deepEqual(sch.prune({ path: "", tags: [], x: "", y: "k" }, s), { path: "", y: "k" });
  assert.deepEqual(sch.missingRequired(s, { path: "" }), ["path"]);
  assert.deepEqual(sch.missingRequired(s, { path: "${trigger.event.path}" }), []);
  assert.deepEqual(sch.stageFromBinding({ type: "mcp_tool", server: "slack", tool: "post" }, { properties: { c: { default: "x" } } }),
    { type: "mcp_tool", server: "slack", tool: "post", args: { c: "x" } });
  assert.deepEqual(sch.stageFromBinding({ type: "gate" }, {}), { type: "gate" });
});

test("variables: trigger fields, upstream outputs only, last-run keys, insertion", () => {
  const catalog = {
    kanban: { event_shape: { board: "s", title: "s" } }, manual: { event_shape: { input: "o" } },
    webhook: { event_shape: { body: "o" } }, cron: { event_shape: { at: "s" } },
  };
  const t = vars.triggerVariables([{ type: "kanban" }, { type: "manual" }, { type: "webhook" }, { type: "cron" }], catalog).map((v) => v.token);
  assert.deepEqual(t, ["${trigger.event.board}", "${trigger.event.title}", "${trigger.input}", "${trigger.body}"]);
  const stages = [
    { id: "a", type: "tool" }, { id: "b", type: "agent", choose: ["x", "y"], run_after: ["a"] },
    { id: "c", type: "tool", run_after: ["b"] }, { id: "z", type: "tool" },
  ];
  assert.deepEqual(vars.upstreamOf(stages, "c").map((s) => s.id), ["a", "b"]);
  const v = vars.stageVariables(stages, "c", { a: { result: "r", extra: 1 } }).map((x) => x.token);
  assert.ok(v.includes("${payload.outputs.a.result}") && v.includes("${payload.outputs.a.extra}"));
  assert.ok(v.includes("${payload.outputs.b.choice}") && !v.some((x) => x.includes(".z.")));
  assert.deepEqual(vars.insertAt("hello world", "${x}", 6, 11), { value: "hello ${x}", caret: 10 });
});

import * as em from "./editorModel.ts";

const doc0 = () => ({ id: "w", triggers: [{ type: "manual" }, { type: "cron", schedule: "0 9 * * *" }], stages: [
  { id: "a", type: "tool", tool: "echo", args: { url: "http://x" } },
  { id: "b", type: "agent", goal: "do   the\nthing", run_after: ["a"] },
] });

test("editorModel: positions fall back to auto layout and prefer stored ones", () => {
  const d = doc0();
  const auto = em.positions(d);
  assert.ok(auto.a.x > auto["@trigger:0"].x && auto.b.x > auto.a.x);
  assert.notDeepEqual(auto["@trigger:0"], auto["@trigger:1"]);
  const moved = em.setPos(d, "a", { x: 10.4, y: 20.6 });
  assert.deepEqual(em.positions(moved).a, { x: 10, y: 21 });
  assert.equal(d.layout, undefined); // immutable
  assert.equal(em.arrange(moved).layout, undefined);
  assert.deepEqual(em.storedLayout({ layout: { a: { x: "bad", y: 1 }, b: { x: 1, y: 2 } } }), { b: { x: 1, y: 2 } });
});

test("editorModel: add/insert stages keep ids unique, edges right and nodes apart", () => {
  const d = doc0();
  const r1 = em.addStageWith(d, { type: "tool", tool: "vault_read" }, "b");
  assert.equal(r1.id, "vault_read1");
  assert.deepEqual(r1.doc.stages.at(-1).run_after, ["b"]);
  const r2 = em.addStageWith(r1.doc, { type: "tool", tool: "vault_read" }, "b"); // same anchor: must not overlap
  assert.equal(r2.id, "vault_read2");
  const p = em.positions(r2.doc);
  assert.notDeepEqual(p.vault_read1, p.vault_read2);
  assert.ok(Math.abs(p.vault_read1.y - p.vault_read2.y) >= em.NODE_H);
  const mid = em.insertBetween(d, "a", "b", { type: "gate", prompt: "ok?" });
  assert.deepEqual(mid.doc.stages.find((s) => s.id === "b").run_after, [mid.id]);
  assert.deepEqual(mid.doc.stages.find((s) => s.id === mid.id).run_after, ["a"]);
  const first = em.insertAtStart(d, { type: "wait", seconds: 5 });
  assert.deepEqual(first.doc.stages.find((s) => s.id === "a").run_after, [first.id]);
  assert.equal(first.doc.stages.find((s) => s.id === first.id).run_after, undefined);
  assert.equal(em.addStageWith({ id: "x" }, { type: "branch" }).doc.stages[0].id, "branch1");
});

test("editorModel: remove/rename keep layout consistent", () => {
  let d = em.setPos(em.setPos(doc0(), "a", { x: 1, y: 2 }), "b", { x: 3, y: 4 });
  const r = em.renameStageClean(d, "a", "first");
  assert.deepEqual(r.layout.first, { x: 1, y: 2 });
  assert.equal(r.layout.a, undefined);
  assert.deepEqual(r.stages[1].run_after, ["first"]);
  assert.equal(em.renameStageClean(d, "a", "Bad Id"), null);
  const rm = em.removeStageClean(d, "a");
  assert.equal(rm.layout.a, undefined);
  assert.equal(rm.stages[0].run_after, undefined);
});

test("editorModel: triggers add/set/remove and layout reindex", () => {
  let d = em.addTrigger(doc0(), "kanban");
  assert.deepEqual(d.triggers[2], { type: "kanban", event: "moved" });
  d = em.setTrigger(d, 2, { type: "kanban", board: "b.md", lane: "", event: "done" });
  assert.deepEqual(d.triggers[2], { type: "kanban", board: "b.md", event: "done" });
  d = em.setPos(em.setPos(d, "@trigger:1", { x: 5, y: 5 }), "@trigger:2", { x: 9, y: 9 });
  d = em.removeTrigger(d, 1);
  assert.equal(d.triggers.length, 2);
  assert.deepEqual(d.layout["@trigger:1"], { x: 9, y: 9 });
  assert.equal(d.layout["@trigger:2"], undefined);
  assert.equal(em.setTrigger(doc0(), 9, { type: "x" }).triggers.length, 2);
});

test("editorModel: summaries and history", () => {
  assert.equal(em.stageSummary({ id: "a", type: "tool", tool: "echo", args: { url: "http://x" } }), "http://x");
  assert.equal(em.stageSummary({ id: "a", type: "agent", goal: "do   the\nthing" }), "do the thing");
  assert.equal(em.stageSummary({ id: "a", type: "mcp_tool", server: "slack", tool: "post" }), "slack · post");
  assert.equal(em.stageSummary({ id: "a", type: "tool", tool: "x", args: { n: 1 } }), "x");
  assert.equal(em.triggerSummary({ type: "kanban", board: "boards/main.md", lane: "Doing", event: "moved" }), "main.md · Doing · moved");
  assert.equal(em.triggerSummary({ type: "manual" }), "");
  let h = em.hNew(1);
  h = em.hPush(h, 2); h = em.hPush(h, 3);
  assert.equal(em.hPush(h, 3), h);
  h = em.hUndo(h); assert.equal(h.present, 2);
  h = em.hUndo(h); h = em.hUndo(h); assert.equal(h.present, 1);
  h = em.hRedo(h); assert.equal(h.present, 2);
  h = em.hPush(h, 9); assert.deepEqual(h.future, []);
  assert.equal(em.hPush(em.hNew(0), 1, 1).past.length, 1);
});


import * as cm from "./catalogModel.ts";

const CAT = [
  { id: "vault", name: "Vault", icon: "folder", category: "tools", kind: "tool", auth: "none", actions: [
    { id: "vault_read", label: "vault_read", description: "", schema: {}, binding: { type: "tool", tool: "vault_read" }, output_hint: "result", mutating: false },
    { id: "vault_write", label: "vault_write", description: "", schema: {}, binding: { type: "tool", tool: "vault_write" }, output_hint: "result", mutating: true }] },
  { id: "mcp:slack", name: "slack", icon: "plug", category: "mcp", kind: "mcp", auth: "mcp_server", connected: true, actions: [
    { id: "post", label: "post", description: "", schema: {}, binding: { type: "mcp_tool", server: "slack", tool: "post" }, output_hint: "result", mutating: true }] },
  { id: "gate", name: "Approval", icon: "shield", category: "native", kind: "builtin", auth: "none", actions: [
    { id: "gate", label: "Approval", description: "", schema: {}, binding: { type: "gate" }, output_hint: "", mutating: false }] },
];

test("catalogModel: connector lookup by stage and mutating steps (unknown = mutating)", () => {
  assert.equal(cm.connectorOf(CAT, { id: "a", type: "tool", tool: "vault_read" }).connector.id, "vault");
  assert.equal(cm.connectorOf(CAT, { id: "a", type: "mcp_tool", server: "slack", tool: "post" }).label, "post");
  assert.equal(cm.connectorOf(CAT, { id: "a", type: "gate" }).label, "Approval");
  assert.deepEqual(cm.connectorOf(CAT, { id: "a", type: "tool", tool: "nope" }), { label: "tool" });
  const doc = { stages: [
    { id: "r", type: "tool", tool: "vault_read" }, { id: "w", type: "tool", tool: "vault_write" },
    { id: "m", type: "mcp_tool", server: "slack", tool: "post" }, { id: "g", type: "gate" }, { id: "wt", type: "wait" },
    { id: "u", type: "tool", tool: "removed_tool" }, { id: "ag", type: "agent", goal: "x" }, { id: "sf", type: "subflow", workflow: "x" },
  ] };
  assert.deepEqual(cm.mutatingSteps(doc, CAT).map((x) => x.id), ["w", "m", "u", "ag", "sf"]);
  assert.deepEqual(cm.mutatingSteps({ stages: [{ id: "r", type: "tool", tool: "vault_read" }] }, CAT), []);
});

test("catalogModel: sample payloads, parsing and run counts", () => {
  const tc = { manual: { sample: { input: { n: 1 } } }, kanban: { sample: { board: "b.md", title: "T" } }, webhook: { sample: { body: { a: 1 } } } };
  const p = cm.payloadsFor({ triggers: [{ type: "manual" }, { type: "kanban" }, { type: "kanban" }, { type: "webhook" }] }, tc);
  assert.deepEqual(p.map((x) => [x.trigger, x.kind]), [["kanban", "event"], ["webhook", "body"], ["manual", "input"]]); // events first, deduped
  assert.deepEqual(p[1].sample, { a: 1 });
  assert.deepEqual(p[0].sample, { board: "b.md", title: "T" });
  assert.deepEqual(p[2].sample, { n: 1 });
  assert.deepEqual(cm.payloadsFor({ triggers: [] }, tc)[0], { trigger: "manual", kind: "input", sample: {} });
  assert.deepEqual(cm.parsePayload(""), { ok: true, value: {} });
  assert.deepEqual(cm.parsePayload('{"a":1}'), { ok: true, value: { a: 1 } });
  for (const bad of ["[1]", "nope", "3", "null"]) assert.equal(cm.parsePayload(bad).ok, false, bad);
  assert.deepEqual(cm.runCounts({ a: { status: "COMPLETED" }, b: { status: "FAILED" }, c: { status: "COMPLETED" } }), { COMPLETED: 2, FAILED: 1 });
});

test("flattenPaths: engine-valid paths, array indices, depth limit", () => {
  const p = vars.flattenPaths({ a: 1, "x-y": { z: "s" }, items: [{ id: 7 }, { id: 8 }], from: true }, "payload.outputs.s");
  const by = Object.fromEntries(p.map((n) => [n.path, n]));
  assert.equal(by["payload.outputs.s.a"].type, "number");
  assert.equal(by["payload.outputs.s['x-y']"].leaf, false);
  assert.equal(by["payload.outputs.s['x-y'].z"].sample, "s");
  assert.equal(by["payload.outputs.s.items[1].id"].sample, 8);
  assert.equal(by["payload.outputs.s['from']"].type, "boolean"); // python keyword -> subscript
  const deep = vars.flattenPaths({ a: { b: { c: 1 } } }, "r", 2);
  assert.ok(deep.find((n) => n.path === "r.a.b").opaque);
  assert.ok(!deep.find((n) => n.path === "r.a.b.c"));
  assert.equal(vars.tokenOf("trigger.event.x"), "${trigger.event.x}");
});

test("dataSources: trigger first, upstream only, run > pin > schema", () => {
  const stages = [
    { id: "a", type: "tool", pin: { fromPin: 1 } },
    { id: "b", type: "tool", pin: { fromPin: 2 }, run_after: ["a"] },
    { id: "c", type: "agent", run_after: ["b"] },
    { id: "d", type: "wait", run_after: ["c"] },
    { id: "other", type: "tool" },
  ];
  const cat = { kanban: { event_shape: { title: "string", id: "string" } } };
  const run = { trigger: { type: "manual", input: { q: "hi" } }, stages: { a: { output: { real: true } } } };
  const s = vars.dataSources({ stages, triggers: [{ type: "kanban" }], stageId: "d", run, triggerCatalog: cat });
  assert.deepEqual(s.map((x) => x.id), ["trigger", "a", "b", "c"]);
  assert.deepEqual(s.map((x) => x.origin), ["run", "run", "pin", "schema"]);
  assert.ok(s[0].paths.some((n) => n.path === "trigger.input.q"));
  assert.ok(s[1].paths.some((n) => n.path === "payload.outputs.a.real"));
  assert.ok(s[2].paths.some((n) => n.path === "payload.outputs.b.fromPin"));
  assert.deepEqual(s[3].paths.map((n) => n.path), ["payload.outputs.c.text"]);
  const noRun = vars.dataSources({ stages, triggers: [{ type: "kanban" }], stageId: "b", triggerCatalog: cat });
  assert.equal(noRun[0].origin, "schema");
  assert.deepEqual(noRun[0].paths.map((n) => n.path), ["trigger.event.title", "trigger.event.id"]);
  assert.equal(noRun[1].origin, "pin");
  assert.deepEqual(vars.dataSources({ stages, triggers: [], stageId: "a" }).length, 0);
});

test("isKnownPath flags unresolvable references only", () => {
  const stages = [{ id: "a", type: "tool" }, { id: "b", type: "tool", run_after: ["a"] }];
  const src = vars.dataSources({ stages, triggers: [], stageId: "b", run: { stages: { a: { output: { x: { y: 1 }, list: [{ id: 1 }] } } } } });
  const idx = vars.pathIndex(src);
  assert.equal(vars.isKnownPath("payload.outputs.a.x.y", idx), true);
  assert.equal(vars.isKnownPath("payload.outputs['a']['x']['y']", idx), true);
  assert.equal(vars.isKnownPath("payload.outputs.a.list[0].id", idx), true);
  assert.equal(vars.isKnownPath("payload.outputs.a.nope", idx), false);
  assert.equal(vars.isKnownPath("payload.outputs.zzz.x", idx), false);
  assert.equal(vars.isKnownPath("something.else", idx), null);
});

test("autocomplete: activeExpr, filterPaths, completeExpr", () => {
  assert.deepEqual(vars.activeExpr("hi ${trig", 9), { start: 5, query: "trig" });
  assert.equal(vars.activeExpr("hi ${a} x", 9), null);
  assert.equal(vars.activeExpr("no expr", 3), null);
  const paths = ["trigger.event.title", "payload.outputs.a.title", "payload.outputs.a.id"];
  assert.deepEqual(vars.filterPaths(paths, "trig"), ["trigger.event.title"]);
  assert.deepEqual(vars.filterPaths(paths, "title"), ["trigger.event.title", "payload.outputs.a.title"]);
  assert.deepEqual(vars.filterPaths(paths, "payload.outputs.a.i"), ["payload.outputs.a.id"]);
  assert.equal(vars.filterPaths(paths, "").length, 3);
  assert.deepEqual(vars.completeExpr("x ${tri", 7, "trigger.event.title"), { value: "x ${trigger.event.title}", caret: 24 });
  assert.deepEqual(vars.completeExpr("${tri} y", 5, "t.x"), { value: "${t.x} y", caret: 6 });
});

test("executableState: needs trigger data and every upstream step finished", () => {
  const stages = [{ id: "a", type: "tool" }, { id: "b", type: "tool", run_after: ["a"] }, { id: "c", type: "tool", run_after: ["b"] }];
  const run = (st) => ({ trigger: { input: {} }, stages: st });
  assert.deepEqual(vars.executableState(stages, "a", null), { ok: false, reason: "trigger", missing: [] });
  assert.deepEqual(vars.executableState(stages, "a", { stages: {} }), { ok: false, reason: "trigger", missing: [] });
  assert.equal(vars.executableState(stages, "a", run({})).ok, true);
  assert.deepEqual(vars.executableState(stages, "c", run({ b: { status: "COMPLETED" } })), { ok: false, reason: "steps", missing: ["a"] });
  assert.equal(vars.executableState(stages, "c", run({ a: { status: "SKIPPED" }, b: { status: "COMPLETED" } })).ok, true);
  assert.deepEqual(vars.executableState(stages, "b", run({ a: { status: "FAILED" } })).missing, ["a"]);
});

test("agent session: id comes from the output (completed) or the status field (failed)", () => {
  assert.equal(ag.stageSessionId({ output: { text: "x", session_id: "s1" } }), "s1");
  assert.equal(ag.stageSessionId({ session_id: "s2", output: undefined }), "s2");
  assert.equal(ag.stageSessionId({ output: { text: "x" } }), undefined);
  assert.equal(ag.stageSessionId({ output: [1] }), undefined);
  assert.equal(ag.stageSessionId(undefined), undefined);
});

test("agent bot options: default first, coordinator not duplicated", () => {
  const o = ag.botOptions([{ id: "main", name: "Nico", handle: "nico" }, { id: "b1", name: "CFO", handle: "cfo", description: "Finance\nmore" }], "Default");
  assert.deepEqual(o.map((x) => x.value), ["", "b1"]);
  assert.equal(o[0].label, "Default");
  assert.equal(o[1].hint, "@cfo · Finance");
});

test("google trigger: defaults, summary and event variables", () => {
  const d = em.addTrigger(doc0(), "google");
  assert.deepEqual(d.triggers[2], { type: "google", event: "mail.received" });
  const [v] = vars.triggerVariables([{ type: "google" }], { google: { event_shape: { account: "string" } } });
  assert.equal(v.token, "${trigger.event.account}");
});

test("delete: a draft calls nothing, not found is success, other errors surface", async () => {
  const { deleteWorkflow } = await import("./editorModel.ts");
  const gone = (e) => e.message === "404";
  let calls = 0;
  await deleteWorkflow(false, async () => { calls++; }, gone);
  assert.equal(calls, 0);
  await deleteWorkflow(true, async () => { calls++; throw new Error("404"); }, gone);
  assert.equal(calls, 1);
  await assert.rejects(deleteWorkflow(true, async () => { throw new Error("500"); }, gone), /500/);
});
