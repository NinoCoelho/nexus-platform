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

const dir = mkdtempSync(join(tmpdir(), "nxp-brand-"));
await build({
  entryPoints: [new URL("./branding.ts", import.meta.url).pathname],
  bundle: true, format: "esm", platform: "node", outfile: join(dir, "b.mjs"), logLevel: "silent",
});
const { brandingToCssVars, DEFAULT_BRANDING } = await import(pathToFileURL(join(dir, "b.mjs")).href);

test("sem marca: tudo cai no tema atual", () => {
  for (const v of [undefined, null, {}]) {
    const out = brandingToCssVars(v);
    assert.equal(out["--brand-primary"], "var(--accent)");
    assert.equal(out["--brand-background"], "var(--bg)");
    assert.equal(out["--brand-font"], "var(--font-ui)");
  }
});

test("cores válidas viram vars; inválidas caem no tema", () => {
  const out = brandingToCssVars({ colors: { primary: "#112233", accent: "red", text: "#FFFFFF" } });
  assert.equal(out["--brand-primary"], "#112233");
  assert.equal(out["--brand-accent"], "var(--accent-hover)");
  assert.equal(out["--brand-text"], "#FFFFFF");
  assert.equal(out["--brand-surface"], "var(--surface)");
});

test("fonte: família segura entra com fallback; injeção é ignorada", () => {
  assert.equal(brandingToCssVars({ font: { family: "Inter" } })["--brand-font"], '"Inter", var(--font-ui)');
  assert.equal(brandingToCssVars({ font: { family: "x;} body{display:none" } })["--brand-font"], "var(--font-ui)");
});

test("padrão tem as 5 cores hex", () => {
  assert.equal(Object.keys(DEFAULT_BRANDING.colors).length, 5);
});
