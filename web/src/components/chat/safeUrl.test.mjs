// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { safeUrlTransform, isExfilImage } from "./safeUrl.ts";

test("allowed schemes pass through unchanged", () => {
  for (const u of [
    "https://example.com/a?b=c:d", "http://example.com", "HTTPS://EXAMPLE.COM",
    "mailto:a@b.co", "tel:+5511999999999", "vault:notes/a.md", "vault://notes/a.md", "kb:intro",
    "KB:intro", "/rel/path", "rel/path.md", "./a:b", "#anchor", "#a:b", "?q=a:b", "//cdn.example.com/x", "",
  ]) assert.equal(safeUrlTransform(u), u, u);
});

test("script-capable and unknown schemes are blocked", () => {
  for (const u of [
    "javascript:alert(1)", "JaVaScRiPt:alert(1)", "java\tscript:alert(1)", "java\nscript:alert(1)",
    " javascript:alert(1)", "\u0001javascript:alert(1)", "\u200bjavascript:alert(1)", "jav\rascript:alert(1)",
    "data:text/html;base64,PHNjcmlwdD4=", "DATA:text/html,x", "vbscript:msgbox(1)",
    "file:///etc/passwd", "blob:https://x.test/uuid", "ftp://x.test", "view-source:https://x.test",
    "custom-app://open",
  ]) assert.equal(safeUrlTransform(u), "", JSON.stringify(u));
});

test("vault:// links keep their path", () => {
  assert.equal(safeUrlTransform("vault://a%20b/c.md"), "vault://a%20b/c.md");
});

test("remote images with a query/fragment are blocked (exfil channel), links are not", () => {
  const evil = "https://evil.test/p.png?d=SECRET";
  assert.equal(safeUrlTransform(evil, "src"), "");
  assert.equal(safeUrlTransform("//evil.test/p.png#SECRET", "src"), "");
  assert.equal(safeUrlTransform(evil, "href"), evil);
  assert.equal(safeUrlTransform("https://cdn.test/logo.png", "src"), "https://cdn.test/logo.png");
  assert.equal(safeUrlTransform("vault://img/a.png?v=1", "src"), "vault://img/a.png?v=1");
  assert.equal(isExfilImage("/local/a.png?x=1"), false);
});
