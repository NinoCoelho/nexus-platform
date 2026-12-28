// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { isStandalone, setEdition, shows } from "./edition.ts";

const read = (p) => readFileSync(new URL(p, import.meta.url), "utf8");
const ids = (src) => [...src.matchAll(/\{ id: "([a-z0-9-]+)"/g)].map((m) => m[1]);
const nav = ids(read("./App.tsx").split("const NAV:")[1].split("];")[0]);
const settings = ids(read("./components/settings/SettingsShell.tsx").split("const SECTIONS")[1].split("];")[0]);
const admin = ids(read("./screens/Admin.tsx").split("const NAV_GROUPS")[1].split("] as const")[0]);

test("the server edition shows everything, and is the default", () => {
  for (const e of [undefined, "server", "???"]) {
    setEdition(e);
    assert.equal(isStandalone(), false);
    assert.ok(nav.every((id) => shows("nav", id)) && admin.every((id) => shows("admin", id)));
  }
});

test("standalone: exactly these entries remain (a new one must be decided here)", () => {
  setEdition("standalone");
  assert.deepEqual(nav.filter((id) => shows("nav", id)), [
    "chat", "sessions", "vault", "calendar", "kanban", "meetings", "workflows", "dashboards", "apps", "mente", "suggestions",
  ]);
  assert.deepEqual(settings.filter((id) => shows("settings", id)), [
    "credentials", "mcp", "skills", "appearance", "agent", "search", "voice", "vault-history", "shortcuts", "about",
  ]);
  assert.deepEqual(admin.filter((id) => shows("admin", id)), [
    "models-router", "routing", "connections", "voice", "defaults", "backup", "agents", "heartbeat", "dreams", "usage",
  ]);
});

test("every place that lists or opens a section goes through the filter", () => {
  assert.match(read("./screens/Admin.tsx"), /TABS\.some\(.*shows\("admin"/);
  assert.match(read("./components/admin/AdminSearch.tsx"), /shows\("admin"/);
  assert.match(read("./components/settings/SettingsShell.tsx"), /shows\("settings"/);
  assert.match(read("./App.tsx"), /shows\("nav"/);
});
