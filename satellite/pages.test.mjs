// Every static page under public/ must at least parse: a syntax error leaves a blank window
// (it happened: an overlay/chat opened empty and nothing in the Rust logs said why).
import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const dir = new URL("./public/", import.meta.url);
for (const f of readdirSync(dir).filter((n) => n.endsWith(".html"))) {
  test(`${f}: inline scripts parse`, () => {
    const html = readFileSync(new URL(f, dir), "utf8");
    const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
    const tmp = mkdtempSync(join(tmpdir(), "page-"));
    scripts.forEach((code, i) => {
      const file = join(tmp, `${f}.${i}.js`);
      writeFileSync(file, code);
      const r = spawnSync(process.execPath, ["--check", file], { encoding: "utf8" });
      assert.equal(r.status, 0, `${f} script #${i}: ${r.stderr}`);
    });
  });
}

for (const f of readdirSync(dir).filter((n) => n.endsWith(".js"))) {
  test(`${f}: parses`, () => {
    const r = spawnSync(process.execPath, ["--check", fileURLToPath(new URL(f, dir))], { encoding: "utf8" });
    assert.equal(r.status, 0, `${f}: ${r.stderr}`);
  });
}
