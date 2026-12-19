// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { applyBotDialog, consultEntries } from "./consult.ts";

const step = (over = {}) => ({
  id: "c1", callId: "c1", name: "bot_consult", status: "running", startedAt: 0,
  args: { bot: "@beto", message: "o que acha?" }, ...over,
});
const msgs = (tools) => [{ role: "user", content: "@beto oi" }, { role: "assistant", content: "", tools }];
const bot = { id: "p-beto", handle: "beto", name: "Beto" };

test("live deltas and tools attach to the matching consult step", () => {
  let m = msgs([step()]);
  m = applyBotDialog(m, { consult_id: "k1", bot, phase: "ask", text: "o que acha?", child_session_id: "ch" });
  m = applyBotDialog(m, { consult_id: "k1", bot, phase: "tool", tool: { name: "vault_read", status: "running" } });
  m = applyBotDialog(m, { consult_id: "k1", bot, phase: "delta", text: "Acho " });
  m = applyBotDialog(m, { consult_id: "k1", bot, phase: "delta", text: "ótimo" });
  const [e] = consultEntries(m[1].tools);
  assert.equal(e.handle, "beto");
  assert.equal(e.ask, "o que acha?");
  assert.equal(e.reply, "Acho ótimo");
  assert.equal(e.status, "running");
  assert.deepEqual(e.tools, [{ name: "vault_read", status: "running" }]);
  assert.equal(e.childSessionId, "ch");
});

test("events that arrive before the tool step are buffered", () => {
  let m = msgs([]);
  m = applyBotDialog(m, { consult_id: "k2", bot, phase: "delta", text: "cedo " });
  assert.equal(m[1].tools.length, 0);
  m = [m[0], { ...m[1], tools: [step({ id: "c2" })] }];
  m = applyBotDialog(m, { consult_id: "k2", bot, phase: "delta", text: "demais" });
  assert.equal(consultEntries(m[1].tools)[0].reply, "cedo demais");
});

test("history steps rebuild the dialog from args + result", () => {
  const result = JSON.stringify({ ok: true, bot: { handle: "beto", name: "Beto" }, reply: "sim", child_session_id: "ch" });
  const entries = consultEntries([
    step({ status: "done", result }),
    { id: "x", name: "vault_read", status: "done", startedAt: 0 },
  ]);
  assert.equal(entries.length, 1);
  assert.deepEqual(
    { h: entries[0].handle, n: entries[0].name, r: entries[0].reply, s: entries[0].status },
    { h: "beto", n: "Beto", r: "sim", s: "done" },
  );
});

test("a failed consult is reported as error", () => {
  const result = JSON.stringify({ ok: false, error: "unknown bot @zeca" });
  const [e] = consultEntries([step({ status: "done", result, args: { bot: "zeca", message: "x" } })]);
  assert.equal(e.status, "error");
  assert.match(e.error, /unknown bot/);
});
