// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import {
  EMPTY_SELECTION, indexTree, selState, toggleFile, toggleFolder, addFiles, removeItem,
  effectiveFiles, selectionStats, checkLimits, toImportRequest, buildSearchQuery, EMPTY_FILTERS,
  fmtBytes, groupSkipped, classifyError, previewMode, isEmptySelection,
} from "./model.ts";

const E = [
  { path: "a", type: "dir" }, { path: "a/x.md", type: "file", size: 10 },
  { path: "a/b", type: "dir" }, { path: "a/b/y.md", type: "file", size: 20 },
  { path: "c.txt", type: "file", size: 5 }, { path: "ab", type: "dir" }, { path: "ab/z.md", type: "file", size: 1 },
];

test("indexTree: folders first, grouped by parent", () => {
  const ix = indexTree(E);
  assert.deepEqual(ix.get("").map((e) => e.path), ["a", "ab", "c.txt"]);
  assert.deepEqual(ix.get("a").map((e) => e.path), ["a/b", "a/x.md"]);
});

test("folder selection swallows inner picks and covers children", () => {
  let s = toggleFile(EMPTY_SELECTION, "a/x.md");
  s = toggleFile(s, "c.txt");
  s = toggleFolder(s, "a");
  assert.deepEqual([...s.files], ["c.txt"]);
  assert.deepEqual([...s.folders], ["a"]);
  assert.equal(selState(s, "a/b/y.md", "file"), "covered");
  assert.equal(selState(s, "ab/z.md", "file"), "off"); // "a" must not match "ab"
  assert.equal(selState(s, "a", "dir"), "on");
  assert.equal(toggleFile(s, "a/x.md"), s); // covered: no-op
  assert.equal(toggleFolder(s, "a/b"), s);
});

test("toggle off, parent after child folder, remove", () => {
  let s = toggleFolder(EMPTY_SELECTION, "a/b");
  s = toggleFolder(s, "a");
  assert.deepEqual([...s.folders], ["a"]);
  s = toggleFolder(s, "a");
  assert.ok(isEmptySelection(s));
  s = addFiles(toggleFolder(EMPTY_SELECTION, "a"), ["a/x.md", "c.txt"]);
  assert.deepEqual([...s.files], ["c.txt"]);
  assert.ok(isEmptySelection(removeItem(removeItem(s, "c.txt", "file"), "a", "dir")));
});

test("effectiveFiles/stats expand folders without duplicates", () => {
  const s = { files: new Set(["a/x.md", "c.txt"]), folders: new Set(["a"]) };
  assert.deepEqual(effectiveFiles(s, E).map((e) => e.path), ["a/b/y.md", "a/x.md", "c.txt"]);
  assert.deepEqual(selectionStats(s, E), { files: 3, bytes: 35 });
});

test("checkLimits mirrors server caps (files include sessions)", () => {
  const lim = { max_import_files: 300, max_import_bytes: 1000 };
  assert.deepEqual(checkLimits({ files: 299, bytes: 10 }, 1, lim), { ok: true, tooManyFiles: false, tooLarge: false });
  assert.equal(checkLimits({ files: 299, bytes: 10 }, 2, lim).tooManyFiles, true);
  assert.equal(checkLimits({ files: 1, bytes: 1001 }, 0, lim).tooLarge, true);
});

test("toImportRequest is sorted and carries dry_run", () => {
  const s = { files: new Set(["b", "a"]), folders: new Set(["z"]) };
  assert.deepEqual(toImportRequest(s, new Set(["s2", "s1"]), true), { files: ["a", "b"], folders: ["z"], sessions: ["s1", "s2"], dry_run: true });
});

test("buildSearchQuery: only set filters, date edges", () => {
  assert.equal(buildSearchQuery(EMPTY_FILTERS, 50), "limit=50");
  const q = new URLSearchParams(buildSearchQuery({ q: " plan ", type: "note", folder: "a/b", since: "2026-01-02", until: "2026-02-03" }));
  assert.equal(q.get("q"), "plan");
  assert.equal(q.get("since"), "2026-01-02T00:00:00");
  assert.equal(q.get("until"), "2026-02-03T23:59:59");
  assert.equal(q.get("folder"), "a/b");
});

test("fmtBytes", () => {
  assert.equal(fmtBytes(512), "512 B");
  assert.equal(fmtBytes(2048), "2.0 KB");
  assert.equal(fmtBytes(64 * 1024 * 1024), "64 MB");
  assert.equal(fmtBytes(null), "—");
});

test("groupSkipped groups by reason, biggest first", () => {
  const g = groupSkipped([{ path: "a", reason: "x" }, { path: "b", reason: "y" }, { path: "c", reason: "y" }]);
  assert.deepEqual(g.map((r) => [r.reason, r.paths.length]), [["y", 2], ["x", 1]]);
});

test("classifyError", () => {
  assert.equal(classifyError(404, "not_found"), "gone");
  assert.equal(classifyError(403, "history_not_granted"), "no_history");
  assert.equal(classifyError(413, "import_too_large"), "too_large");
  assert.equal(classifyError(502, "source_unavailable"), "unavailable");
  assert.equal(classifyError(503, "recipient_unavailable"), "unavailable");
  assert.equal(classifyError(403, "path_not_allowed"), "other");
});

test("previewMode", () => {
  assert.equal(previewMode({ binary: true, truncated: false }), "binary");
  assert.equal(previewMode({ binary: false, truncated: true }), "truncated");
  assert.equal(previewMode({ binary: false, truncated: false }), "full");
});
