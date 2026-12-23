// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { detectOs, macInstaller, linuxBinaries, hasInstallScript, linuxOneLiner } from "./satelliteInstallModel.ts";

const f = (filename, platform) => ({ filename, size: 1, url: `/download/satellite/${filename}`, platform });

test("detectOs", () => {
  assert.equal(detectOs("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"), "macos");
  assert.equal(detectOs("Mozilla/5.0 (Windows NT 10.0; Win64; x64)"), "windows");
  assert.equal(detectOs("Mozilla/5.0 (X11; Linux x86_64)"), "linux");
  assert.equal(detectOs(""), "macos");
});

test("macInstaller prefers dmg, null when absent", () => {
  const files = [f("a.app.tar.gz", "macos"), f("a.dmg", "macos"), f("install.sh", "linux")];
  assert.equal(macInstaller(files).filename, "a.dmg");
  assert.equal(macInstaller([f("install.sh", "linux")]), null);
  assert.equal(macInstaller([]), null);
});

test("linux helpers", () => {
  const files = [f("install.sh", "linux"), f("nexus-satellite-1.0.0-linux-x86_64.tar.gz", "linux"), f("a.dmg", "macos")];
  assert.deepEqual(linuxBinaries(files).map((x) => x.filename), ["nexus-satellite-1.0.0-linux-x86_64.tar.gz"]);
  assert.equal(hasInstallScript(files), true);
  assert.equal(hasInstallScript([]), false);
  assert.equal(
    linuxOneLiner("https://g.x", "AB-12"),
    "curl -fsSL https://g.x/download/satellite/install.sh | sudo sh -s -- --server https://g.x --code AB-12",
  );
});
