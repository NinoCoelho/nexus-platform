import test from "node:test";
import assert from "node:assert/strict";
import * as cron from "./cron.ts";
import * as cond from "./condition.ts";
import * as sch from "./schema.ts";
import * as vars from "./variables.ts";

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
