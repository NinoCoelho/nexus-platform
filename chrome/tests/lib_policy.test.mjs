// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { decide, isMutable, isSensitiveField, unsupportedReason, describeAction } from "../lib/policy.js";

test("leitura roda sem perguntar", () => {
  for (const a of ["read", "screenshot", "find_element", "scroll", "page_signature"]) {
    assert.equal(decide({ action: a }), "run", a);
  }
});

test("ações mutáveis sempre pedem confirmação", () => {
  for (const a of ["click", "type", "navigate"]) assert.equal(decide({ action: a }), "confirm", a);
});

test("ação desconhecida é tratada como mutável (falha segura)", () => {
  assert.equal(isMutable("algo_novo"), true);
  assert.equal(decide({ action: "algo_novo" }), "confirm");
});

test("o servidor pode apertar, nunca afrouxar", () => {
  assert.equal(decide({ action: "read", serverMutable: true }), "confirm");
  assert.equal(decide({ action: "click", serverMutable: false }), "confirm");
});

test("confiança por site vale só para a ação e a origem escolhidas", () => {
  const trusted = { "https://a.com": ["click"] };
  assert.equal(decide({ action: "click", origin: "https://a.com", trusted }), "run");
  assert.equal(decide({ action: "type", origin: "https://a.com", trusted }), "confirm");
  assert.equal(decide({ action: "click", origin: "https://b.com", trusted }), "confirm");
});

test("js, fill_login e ações do núcleo local são negadas", () => {
  for (const a of ["js", "fill_login", "extract", "replay"]) {
    assert.equal(decide({ action: a, origin: "https://a.com", trusted: { "https://a.com": [a] } }), "deny");
  }
  assert.match(unsupportedReason("js"), /JavaScript/);
  assert.equal(unsupportedReason("read"), null);
});

test("campos sensíveis", () => {
  assert.equal(isSensitiveField({ type: "password" }), true);
  assert.equal(isSensitiveField({ type: "text", autocomplete: "one-time-code" }), true);
  assert.equal(isSensitiveField({ type: "text", name: "senha" }), true);
  assert.equal(isSensitiveField({ type: "text", name: "email" }), false);
});

test("a descrição não vaza o valor digitado", () => {
  const d = describeAction("type", { selector: "#q", value: "segredo123" });
  assert.ok(!d.includes("segredo123"));
});
