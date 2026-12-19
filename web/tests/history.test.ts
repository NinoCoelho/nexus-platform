// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Rodar: node --test web/tests/   (Node >= 22 remove os tipos sozinho)
import { test } from "node:test";
import assert from "node:assert/strict";
import { historyToMsgs, historyToThread, type HistoryRow } from "../src/components/chat/history.ts";

const rows: HistoryRow[] = [
  { role: "user", content: "faz isso", seq: 100 },
  { role: "assistant", content: "Fazendo os dois.", seq: 101,
    tool_calls: [{ id: "a", name: "skill_view", arguments: "{\"name\":\"x\"}" }, { id: "b", name: "terminal", arguments: "{}" }] },
  { role: "tool", content: "{\"ok\": true}", seq: 102, tool_call_id: "a" },
  { role: "tool", content: "{\"ok\": false, \"error\": \"boom\"}", seq: 103, tool_call_id: "b" },
  { role: "assistant", content: null, seq: 104, tool_calls: [{ id: "c", name: "kb_search", arguments: "{}" }] },
  { role: "tool", content: "{\"ok\": true}", seq: 105, tool_call_id: "c" },
  { role: "assistant", content: "Feito. Resumo.", seq: 106, pinned: true },
  { role: "user", content: "falta algo mais?", seq: 107 },
  { role: "assistant", content: "Não.", seq: 108 },
];

test("one assistant bubble per turn, with the answers to each question", () => {
  const m = historyToMsgs(rows);
  assert.deepEqual(m.map((x) => x.role), ["user", "assistant", "user", "assistant"]);
  assert.equal(m[1].content, "Fazendo os dois.\n\nFeito. Resumo.");
  assert.equal(m[3].content, "Não.");
});

test("tools become a timeline with result and error", () => {
  const [, a] = historyToMsgs(rows);
  assert.deepEqual(a.tools?.map((s) => [s.name, s.status]), [["skill_view", "done"], ["terminal", "error"], ["kb_search", "done"]]);
  assert.deepEqual(a.tools?.[0].args, { name: "x" });
});

test("seq and pinned come from the turn's last message", () => {
  const [, a] = historyToMsgs(rows);
  assert.equal(a.seq, 106);
  assert.equal(a.pinned, true);
});

test("tool rows don't become bubbles and a tools-only turn keeps its steps", () => {
  const m = historyToMsgs([
    { role: "user", content: "x", seq: 0 },
    { role: "assistant", content: null, seq: 1, tool_calls: [{ id: "z", name: "t", arguments: "{}" }] },
    { role: "tool", content: "ok", seq: 2, tool_call_id: "z" },
  ]);
  assert.equal(m.length, 2);
  assert.equal(m[1].content, "");
  assert.equal(m[1].tools?.length, 1);
});

test("question without a text answer (compaction leftover) leaves the screen and is counted", () => {
  const { messages, dropped } = historyToThread([
    { role: "user", content: "faz isso", seq: 0 },
    { role: "user", content: "falta algo mais?", seq: 1 },
    { role: "assistant", content: null, seq: 2, tool_calls: [{ id: "a", name: "t", arguments: "{}" }] },
    { role: "tool", content: "ok", seq: 3, tool_call_id: "a" },
    { role: "user", content: "terminou?", seq: 4 },
    { role: "assistant", content: "Quase.", seq: 5 },
    { role: "user", content: "e agora?", seq: 6 },
  ]);
  assert.equal(dropped, 2);
  assert.deepEqual(messages.map((m) => m.content), ["terminou?", "Quase.", "e agora?"]);
});
