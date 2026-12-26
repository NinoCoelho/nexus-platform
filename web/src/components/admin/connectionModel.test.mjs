// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { commandText, configOf, EMPTY, formOf, parseCommand } from "./connectionModel.ts";

const conn = (type, config) => ({ id: "1", name: "c", type, enabled: true, config, has_secrets: false, access: [] });
const roundTrip = (type, config) => configOf(formOf(conn(type, config)));

test("saving an API connection untouched keeps everything the form does not show", () => {
  const cfg = {
    base_url: "https://a.test", confirm_mutating: true, allow: ["get"], timeout_s: 90,
    operations: [{ id: "get", method: "GET", path: "/x" }], headers: { "X-Tenant": "t", "X-Key": "••••" },
    spec_headers: { Authorization: "••••" }, spec: { openapi: "3.0.0", paths: {} },
    auth: { type: "oauth2_client", token_url: "https://a.test/t", client_id: "id", scope: "a b", audience: "z" },
    auth_params: { client_secret: "••••", extra: "1" },
  };
  assert.deepEqual(roundTrip("api", cfg), cfg);
});

test("API: changing the login kind drops the old one; clearing a field removes it", () => {
  const f = formOf(conn("api", { base_url: "https://a.test", spec: "x: 1", timeout_s: 5, auth: { type: "bearer" }, auth_params: { token: "••••" } }));
  const out = configOf({ ...f, authType: "header", secret: "new", spec: "" });
  assert.deepEqual(out.auth, { type: "header", name: "X-API-Key" });
  assert.deepEqual(out.auth_params, { api_key: "new" });
  assert.equal("spec" in out, false);
  assert.equal(out.timeout_s, 5);
});

test("MCP: untouched stdio and http round-trip, odd values included", () => {
  const stdio = { transport: "stdio", auth: "none", command: ["python", "-c", "a = 1\nprint(a)"], env: { A: " x " }, cwd: "/srv" };
  assert.deepEqual(roundTrip("mcp", stdio), stdio);
  const http = { transport: "sse", auth: "oauth", url: "https://m.test", headers: { "X-A": "1" }, read_only_tools: ["list"], timeout_s: 3 };
  assert.deepEqual(roundTrip("mcp", http), http);
});

test("MCP: switching the transport drops the other one's fields", () => {
  const f = formOf(conn("mcp", { transport: "sse", auth: "oauth", url: "https://m.test", headers: { A: "1" } }));
  assert.deepEqual(configOf({ ...f, transport: "stdio", command: "npx -y pkg" }), { transport: "stdio", auth: "none", command: ["npx", "-y", "pkg"] });
});

test("command: one argument per line, or a shell-like single line", () => {
  assert.deepEqual(parseCommand("npx\n-y\n/My Files/server\n\n"), ["npx", "-y", "/My Files/server"]);
  assert.deepEqual(parseCommand(`run "/My Files/x" --name='a b' "say \\"hi\\"" C:\\bin`), ["run", "/My Files/x", "--name=a b", 'say "hi"', "C:\\bin"]);
  assert.deepEqual(parseCommand("  "), []);
  for (const c of [["/My Files/server"], ['a "b" \\c'], ["npx", "a b", "c"], ["npx"]]) assert.deepEqual(parseCommand(commandText(c)), c);
});

test("a new connection carries only what was filled in", () => {
  assert.deepEqual(configOf({ ...EMPTY, url: " https://m.test " }), { transport: "streamable-http", auth: "none", url: "https://m.test" });
});
