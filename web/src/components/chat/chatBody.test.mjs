// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { buildChatBody } from "./chatBody.ts";

test("mode sempre presente, default auto", () => {
  assert.equal(buildChatBody({ text: "a", botId: "b" }).mode, "auto");
  assert.equal(buildChatBody({ text: "a", botId: "b", mode: "execute" }).mode, "execute");
});

test("enqueue: corpo equivalente ao antigo mais mode", () => {
  assert.deepEqual(
    buildChatBody({ text: "vai", botId: "b", sessionId: "s1", mode: "execute" }),
    { message: "vai", surface: "web", project_id: "b", session_id: "s1", mode: "execute" },
  );
});

test("campos opcionais só quando presentes", () => {
  const bare = buildChatBody({ text: "a", botId: "b", reasoning: "auto", attachments: [] });
  assert.deepEqual(Object.keys(bare).sort(), ["message", "mode", "project_id", "surface"]);
  const full = buildChatBody({
    text: "a", botId: "b", sessionId: "s", model: "m", mode: "plan", reasoning: "high",
    attachments: [{ vaultPath: "p", mime: "text/plain" }],
  });
  assert.equal(full.model, "m");
  assert.deepEqual(full.inference, { reasoning: "high" });
  assert.deepEqual(full.attachments, [{ vault_path: "p", mime_type: "text/plain" }]);
});

test("turno pós-approve manda mode=execute; toggle manda auto|plan", () => {
  assert.equal(buildChatBody({ text: "Execute the plan.", botId: "b", mode: "execute" }).mode, "execute");
  assert.equal(buildChatBody({ text: "a", botId: "b", mode: "plan" }).mode, "plan");
});
