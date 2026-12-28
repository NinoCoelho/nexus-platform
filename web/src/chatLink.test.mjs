// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "esbuild";

const dir = mkdtempSync(join(tmpdir(), "nxp-chatlink-"));
await build({
  entryPoints: [new URL("./chatLink.ts", import.meta.url).pathname],
  bundle: true, format: "esm", platform: "node", outfile: join(dir, "l.mjs"), logLevel: "silent",
});
const { chatLinkFromHash } = await import(pathToFileURL(join(dir, "l.mjs")).href);

test("plain link opens the chat", () => {
  assert.deepEqual(chatLinkFromHash("#/chat/abc-123"), { sessionId: "abc-123", requestId: undefined, peek: false });
});

test("request and peek open the popup", () => {
  assert.deepEqual(chatLinkFromHash("#/chat/s1?request=r%209"), { sessionId: "s1", requestId: "r 9", peek: true });
  assert.equal(chatLinkFromHash("#/chat/s1?peek=1").peek, true);
});

test("ignores other hashes, broken escapes and ids that could leave the path", () => {
  for (const hash of ["", "#/vault/a", "#/chat/", "#/chat/%E0%A4", "#/chat/..", "#/chat/a%2F..%2Fb", "#/chat/__workflows__"]) {
    assert.equal(chatLinkFromHash(hash), null, hash);
  }
});
