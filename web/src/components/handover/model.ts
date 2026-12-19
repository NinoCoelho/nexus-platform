// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure logic of the Handover screen (recipient side): selection with folder
// expansion, filter -> query string, limit checks, error classification.
// No React / DOM so it runs under `node --test`.

export type TreeEntry = { path: string; type: "file" | "dir"; size?: number | null; mtime?: number | null };
export type Limits = { max_import_files: number; max_import_bytes: number };
export type Selection = { files: ReadonlySet<string>; folders: ReadonlySet<string> };
export type SelState = "on" | "covered" | "off";

export const EMPTY_SELECTION: Selection = { files: new Set(), folders: new Set() };

export function isUnder(path: string, folder: string): boolean {
  return path === folder || path.startsWith(folder + "/");
}

export function baseName(path: string): string {
  const i = path.lastIndexOf("/");
  return i < 0 ? path : path.slice(i + 1);
}

function parentOf(path: string): string {
  const i = path.lastIndexOf("/");
  return i < 0 ? "" : path.slice(0, i);
}

/** parent folder ("" = root) -> direct children, folders first then by name. */
export function indexTree(entries: readonly TreeEntry[]): Map<string, TreeEntry[]> {
  const out = new Map<string, TreeEntry[]>();
  for (const e of entries) {
    const p = parentOf(e.path);
    const list = out.get(p);
    if (list) list.push(e);
    else out.set(p, [e]);
  }
  for (const list of out.values()) {
    list.sort((a, b) => (a.type === b.type ? a.path.localeCompare(b.path) : a.type === "dir" ? -1 : 1));
  }
  return out;
}

/** A file/folder is "covered" when a selected ancestor folder already includes it. */
export function selState(sel: Selection, path: string, type: "file" | "dir"): SelState {
  for (const f of sel.folders) if (f !== path && isUnder(path, f)) return "covered";
  if (type === "dir" ? sel.folders.has(path) : sel.files.has(path)) return "on";
  return "off";
}

export function toggleFile(sel: Selection, path: string): Selection {
  const st = selState(sel, path, "file");
  if (st === "covered") return sel; // uncheck the folder instead
  const files = new Set(sel.files);
  if (st === "on") files.delete(path);
  else files.add(path);
  return { files, folders: sel.folders };
}

/** Selecting a folder swallows the files/sub-folders already picked inside it. */
export function toggleFolder(sel: Selection, folder: string): Selection {
  const st = selState(sel, folder, "dir");
  if (st === "covered") return sel;
  const folders = new Set(sel.folders);
  if (st === "on") {
    folders.delete(folder);
    return { files: sel.files, folders };
  }
  for (const f of [...folders]) if (isUnder(f, folder)) folders.delete(f);
  const files = new Set([...sel.files].filter((p) => !isUnder(p, folder)));
  folders.add(folder);
  return { files, folders };
}

/** Adds search hits as individual files (skipping the ones a folder already covers). */
export function addFiles(sel: Selection, paths: readonly string[]): Selection {
  const files = new Set(sel.files);
  for (const p of paths) if (selState(sel, p, "file") === "off") files.add(p);
  return { files, folders: sel.folders };
}

export function removeItem(sel: Selection, path: string, type: "file" | "dir"): Selection {
  if (type === "file") {
    const files = new Set(sel.files);
    files.delete(path);
    return { files, folders: sel.folders };
  }
  const folders = new Set(sel.folders);
  folders.delete(path);
  return { files: sel.files, folders };
}

export function isEmptySelection(sel: Selection): boolean {
  return sel.files.size === 0 && sel.folders.size === 0;
}

/** Files that the import would copy (explicit + expanded folders), sorted. */
export function effectiveFiles(sel: Selection, entries: readonly TreeEntry[]): TreeEntry[] {
  const out: TreeEntry[] = [];
  for (const e of entries) {
    if (e.type !== "file") continue;
    if (sel.files.has(e.path) || [...sel.folders].some((f) => isUnder(e.path, f))) out.push(e);
  }
  return out.sort((a, b) => a.path.localeCompare(b.path));
}

export type Stats = { files: number; bytes: number };

export function selectionStats(sel: Selection, entries: readonly TreeEntry[]): Stats {
  const fs = effectiveFiles(sel, entries);
  return { files: fs.length, bytes: fs.reduce((n, e) => n + (e.size ?? 0), 0) };
}

export type LimitCheck = { ok: boolean; tooManyFiles: boolean; tooLarge: boolean };

/** Mirrors the server cap (files + sessions <= max files; summed bytes <= max bytes). */
export function checkLimits(stats: Stats, sessions: number, limits: Limits): LimitCheck {
  const tooManyFiles = stats.files + sessions > limits.max_import_files;
  const tooLarge = stats.bytes > limits.max_import_bytes;
  return { ok: !tooManyFiles && !tooLarge, tooManyFiles, tooLarge };
}

export type ImportRequest = { files: string[]; folders: string[]; sessions: string[]; dry_run: boolean };

export function toImportRequest(sel: Selection, sessions: Iterable<string>, dryRun: boolean): ImportRequest {
  return {
    files: [...sel.files].sort(),
    folders: [...sel.folders].sort(),
    sessions: [...sessions].sort(),
    dry_run: dryRun,
  };
}

export type Filters = { q: string; type: string; folder: string; since: string; until: string };
export const EMPTY_FILTERS: Filters = { q: "", type: "", folder: "", since: "", until: "" };

export function hasActiveFilter(f: Filters): boolean {
  return Boolean(f.q.trim() || f.type || f.folder || f.since || f.until);
}

/** <input type=date> values (YYYY-MM-DD) -> the ISO bounds the API expects (UTC day edges). */
export function buildSearchQuery(f: Filters, limit = 50): string {
  const p = new URLSearchParams();
  if (f.q.trim()) p.set("q", f.q.trim());
  if (f.type) p.set("type", f.type);
  if (f.folder) p.set("folder", f.folder);
  if (f.since) p.set("since", `${f.since}T00:00:00`);
  if (f.until) p.set("until", `${f.until}T23:59:59`);
  p.set("limit", String(limit));
  return p.toString();
}

export function fmtBytes(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 10 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`;
}

export type Skipped = { path: string; reason: string };

export function groupSkipped(skipped: readonly Skipped[]): { reason: string; paths: string[] }[] {
  const by = new Map<string, string[]>();
  for (const s of skipped) by.set(s.reason, [...(by.get(s.reason) ?? []), s.path]);
  return [...by.entries()].map(([reason, paths]) => ({ reason, paths })).sort((a, b) => b.paths.length - a.paths.length);
}

export type ErrorKind = "gone" | "no_history" | "too_large" | "unavailable" | "other";

/** Maps the gateway answer to a UI state; never matches on message text. */
export function classifyError(status: number, code: string): ErrorKind {
  if (status === 404 && code !== "grant_not_found") return "gone";
  if (code === "history_not_granted") return "no_history";
  if (status === 413 || code === "import_too_large") return "too_large";
  if (status === 502 || status === 503 || code === "source_unavailable" || code === "recipient_unavailable") return "unavailable";
  return "other";
}

export function previewMode(r: { binary: boolean; truncated: boolean }): "binary" | "truncated" | "full" {
  return r.binary ? "binary" : r.truncated ? "truncated" : "full";
}

export const TYPE_FILTERS = ["note", "text", "image", "document"] as const;
