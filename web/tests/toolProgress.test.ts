// Rodar: node --test web/tests/   (Node >= 22 remove os tipos sozinho)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  accumulateProgress, applyToolProgress, previewOf, PROGRESS_BUFFER_MAX, PROGRESS_PREVIEW_MAX,
} from "../src/components/chat/toolProgress.ts";
import { applyToolEvent, settleTools } from "../src/components/chat/streamEvents.ts";
import type { Msg } from "../src/components/chat/chatUtils.ts";

const running = (): Msg[] =>
  applyToolEvent([{ role: "assistant", content: "" }], { name: "terminal", call_id: "c1", args: { command: "ls" } }, 0);

test("acumula chunks em ordem e ignora seq repetido (replay)", () => {
  let p = accumulateProgress(undefined, 0, "a");
  p = accumulateProgress(p, 1, "b");
  const again = accumulateProgress(p, 1, "b");
  assert.equal(again, p);
  assert.equal(p.text, "ab");
});

test("buffer vira cauda com contagem de descartados", () => {
  const p = accumulateProgress(undefined, 0, "x".repeat(PROGRESS_BUFFER_MAX + 10));
  assert.equal(p.text.length, PROGRESS_BUFFER_MAX);
  assert.equal(p.dropped, 10);
});

test("preview recolhido mostra só o fim, cortando em quebra de linha", () => {
  const text = Array.from({ length: 2000 }, (_, i) => `linha ${i}`).join("\n");
  const prev = previewOf({ text, seq: 1, dropped: 0 });
  assert.ok(prev.text.length <= PROGRESS_PREVIEW_MAX);
  assert.ok(prev.text.endsWith("linha 1999"));
  assert.ok(prev.hidden > 0 && prev.text.startsWith("linha "));
});

test("tool_progress entra no passo rodando e o resultado final o descarta", () => {
  let m = running();
  m = applyToolProgress(m, { tool: "terminal", seq: 0, text: "olá\n" });
  m = applyToolProgress(m, { tool: "terminal", seq: 1, text: "mundo\n" });
  assert.equal(m[0].tools?.[0].progress?.text, "olá\nmundo\n");
  m = applyToolEvent(m, { name: "terminal", call_id: "c1", result: "ok" }, 5);
  assert.equal(m[0].tools?.[0].progress, undefined);
  assert.equal(m[0].tools?.[0].status, "done");
  // chunk atrasado depois do fim é ignorado
  assert.equal(applyToolProgress(m, { tool: "terminal", seq: 2, text: "tarde" }), m);
});

test("sem passo em execução, tool diferente ou texto vazio: não muda nada", () => {
  const m = running();
  assert.equal(applyToolProgress(m, { tool: "browser", seq: 0, text: "x" }), m);
  assert.equal(applyToolProgress(m, { tool: "terminal", seq: 0, text: "" }), m);
  const empty: Msg[] = [];
  assert.equal(applyToolProgress(empty, { text: "x" }), empty);
});

test("fim do turno limpa a saída parcial", () => {
  const m = settleTools(applyToolProgress(running(), { tool: "terminal", seq: 0, text: "x" }), 9);
  assert.equal(m[0].tools?.[0].progress, undefined);
});
