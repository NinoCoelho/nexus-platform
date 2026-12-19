// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Mudou o código da extensão → a versão do manifest tem de subir (senão o Chrome não atualiza
// quem já instalou e Configurações não avisa). `chrome/build.sh` sobe e grava o estado.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("o código da extensão não mudou sem uma versão nova", () => {
  const r = spawnSync("python3", ["source-state.py", "check"], { cwd: ROOT, encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr || "rode chrome/build.sh");
});
