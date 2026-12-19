// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Extension code changed → the manifest version must go up (otherwise Chrome doesn't update
// existing installs and Settings doesn't warn). `chrome/build.sh` bumps it and records the state.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("extension code did not change without a new version", () => {
  const r = spawnSync("python3", ["source-state.py", "check"], { cwd: ROOT, encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr || "rode chrome/build.sh");
});
