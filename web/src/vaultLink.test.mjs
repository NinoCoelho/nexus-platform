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

const dir = mkdtempSync(join(tmpdir(), "nxp-link-"));
await build({
  entryPoints: [new URL("./vaultLink.ts", import.meta.url).pathname],
  bundle: true, format: "esm", platform: "node", outfile: join(dir, "l.mjs"), logLevel: "silent",
});
const { vaultLinkFor, vaultPathFromHash } = await import(pathToFileURL(join(dir, "l.mjs")).href);

test("round-trips paths with spaces, accents and reserved characters", () => {
  for (const path of ["Shared/Time Comercial/ata #3 (50%)?.md", "notas/reunião.md", "Shared/Time/"]) {
    const url = new URL(vaultLinkFor("https://x.example", path));
    assert.equal(vaultPathFromHash(url.hash), path);
  }
});

test("ignores other hashes and broken escapes", () => {
  for (const hash of ["", "#/apps/crm", "#/vault/", "#/vault/%E0%A4"]) assert.equal(vaultPathFromHash(hash), null);
});
