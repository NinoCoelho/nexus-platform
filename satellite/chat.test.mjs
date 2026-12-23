import test from "node:test";
import assert from "node:assert/strict";
import { applyEvent, beginTurn, classifyError, newChat, queueTurn } from "./src/chat.ts";
import { route, botLabel, pickTrigger, botMatches, applyPick, fileInsert, cmdMatches, parseCommand } from "./src/route.ts";

const fmtErr = (d) => `ERR:${d}`;
const fmtNote = (k, d) => `${k}:${d.name ?? d.handle ?? ""}`;
const ev = (c, ev, data = {}) => applyEvent(c, { ev, data }, fmtErr, fmtNote);

test("streaming builds one assistant message and settles on end", () => {
  const c = newChat();
  beginTurn(c, "hi");
  ev(c, "delta", { text: "Hel" });
  ev(c, "delta", { text: "lo" });
  ev(c, "done", { reply: "Hello" });
  ev(c, "end");
  assert.deepEqual(c.msgs.map((m) => [m.role, m.text]), [["u", "hi"], ["a", "Hello"]]);
  assert.equal(c.busy, false);
});

test("routing and tool notes sit before the answer; an empty placeholder never survives", () => {
  const c = newChat();
  beginTurn(c, "x");
  ev(c, "routed", { handle: "nico" });
  ev(c, "tool", { name: "web" });
  ev(c, "delta", { text: "ok" });
  ev(c, "end");
  assert.deepEqual(c.msgs.map((m) => m.role), ["u", "t", "t", "a"]);
  const d = newChat();
  beginTurn(d, "y");
  ev(d, "end");
  assert.deepEqual(d.msgs.map((m) => m.role), ["u"]);
});

test("done carries the reply when nothing streamed; errors replace the placeholder", () => {
  const c = newChat();
  beginTurn(c, "x");
  ev(c, "done", { reply: "whole" });
  assert.equal(c.msgs.at(-1).text, "whole");
  const e = newChat();
  beginTurn(e, "x");
  ev(e, "error", { detail: "boom" });
  ev(e, "end");
  assert.deepEqual(e.msgs.map((m) => [m.role, m.text]), [["u", "x"], ["e", "ERR:boom"]]);
});

test("error classification", () => {
  assert.equal(classifyError("not_paired"), "unpaired");
  assert.equal(classifyError("HTTP 401: x"), "unpaired");
  assert.equal(classifyError("auth: Dead"), "expired");
  assert.equal(classifyError("model 'x' has no vision support"), "novision");
  assert.equal(classifyError("boom"), "other");
});

test("routing: named bot, else the master; e-mails and unknown handles do not hijack", () => {
  const bots = [
    { id: "main", kind: "coordinator", name: "Nico", handle: "nico", session_id: "s" },
    { id: "p1", kind: "bot", name: "Grono", handle: "grono", session_id: "" },
  ];
  assert.equal(route(bots, "@grono olha isso").bot.id, "p1");
  assert.equal(route(bots, "oi"), null); // nobody named: the quick chat
  assert.equal(route(bots, "me@grono.com ou @ninguem"), null);
  assert.equal(botLabel(route(bots, "@nico oi")), "★ @nico");
  assert.equal(route([], "oi"), null);
});

test("suggestions attach to the last assistant message and survive the done event", () => {
  const c = newChat();
  beginTurn(c, "what is this?");
  ev(c, "delta", { text: "A P&L." });
  ev(c, "suggestions", { items: [{ bot: "fino", label: "Impact", message: "evaluate" }] });
  ev(c, "done", { reply: "A P&L." });
  ev(c, "end");
  assert.equal(c.msgs.at(-1).suggestions.length, 1);
  assert.equal(c.msgs.at(-1).text, "A P&L.");
});

test("@ and # autocomplete triggers, filtering and insertion", () => {
  assert.deepEqual(pickTrigger("oi @gro"), { kind: "bot", query: "gro", start: 3 });
  assert.deepEqual(pickTrigger("veja #notes/ab"), { kind: "file", query: "notes/ab", start: 5 });
  assert.deepEqual(pickTrigger('veja #"my dir/a'), { kind: "file", query: "my dir/a", start: 5 });
  assert.equal(pickTrigger("me@grono"), null); // an e-mail is not a mention
  assert.equal(pickTrigger("oi @grono "), null); // already finished
  const bots = [{ id: "m", kind: "coordinator", name: "Nico", handle: "nico", session_id: "" }, { id: "p", kind: "bot", name: "Grono", handle: "grono", session_id: "" }];
  assert.deepEqual(botMatches(bots, "gr").map((b) => b.handle), ["grono"]);
  assert.equal(botMatches(bots, "").length, 2);
  const t = pickTrigger("oi @gr");
  assert.deepEqual(applyPick("oi @gr", 6, t, "@grono"), { text: "oi @grono ", caret: 10 });
  assert.equal(fileInsert("a b.md"), '#"a b.md"');
});

test("tool calls collapse into one note per turn", () => {
  const c = newChat();
  beginTurn(c, "x");
  for (const n of ["tool_search", "web_search", "web_search", "tool_search", "web_scrape"]) ev(c, "tool", { name: n });
  ev(c, "delta", { text: "ok" });
  ev(c, "end");
  assert.deepEqual(c.msgs.map((m) => m.role), ["u", "t", "a"]);
  assert.equal(c.msgs[1].text, "tool:tool_search, web_search, web_scrape");
});

import { renderMd } from "./src/md.ts";
test("markdown: escapes first, supports the basics, links only http(s)", () => {
  assert.equal(renderMd("<img src=x onerror=1>"), "<p>&lt;img src=x onerror=1&gt;</p>");
  assert.equal(renderMd("**a** and `b`"), "<p><strong>a</strong> and <code>b</code></p>");
  assert.equal(renderMd("- x\n- y"), "<ul><li>x</li><li>y</li></ul>");
  assert.match(renderMd("[s](https://a.b/c)"), /<a href="https:\/\/a\.b\/c"/);
  assert.doesNotMatch(renderMd("[s](javascript:alert(1))"), /<a /);
  assert.equal(renderMd("```\n<b>\n```"), "<pre><code>&lt;b&gt;</code></pre>");
});

test("a message sent while a turn runs waits as a chip, then gets its own turn", () => {
  const c = newChat();
  beginTurn(c, "first");
  queueTurn(c, "second");
  assert.deepEqual(c.queue, ["second"]);
  ev(c, "delta", { text: "A1" }); // the running answer is not pushed below the queued message
  ev(c, "end");
  assert.equal(c.busy, false);
  assert.deepEqual(c.msgs.map((m) => m.text), ["first", "A1"]);
  ev(c, "next"); // Rust started it
  assert.equal(c.busy, true);
  assert.deepEqual(c.queue, []);
  ev(c, "delta", { text: "A2" });
  ev(c, "end");
  assert.deepEqual(c.msgs.map((m) => m.text), ["first", "A1", "second", "A2"]);
});

test("/ command autocomplete and /clear parsing", () => {
  assert.deepEqual(pickTrigger("/"), { kind: "cmd", query: "", start: 0 });
  assert.deepEqual(pickTrigger("/cl"), { kind: "cmd", query: "cl", start: 0 });
  assert.equal(pickTrigger("veja /cl"), null); // only at the start
  assert.equal(pickTrigger("/home/x"), null); // a path is not a command
  assert.deepEqual(cmdMatches("ze").map((c) => c.name), ["clear"]);
  assert.equal(cmdMatches("x").length, 0);
  for (const t of ["/clear", " /zerar ", "/NEW", "/limpar"]) assert.equal(parseCommand(t), "clear");
  for (const t of ["/clearx", "oi /clear", "/clear now", "clear"]) assert.equal(parseCommand(t), null);
});
