// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure logic of "Publish to dashboard" (app widget -> dashboard).

/** Suggested title for a new dashboard: the widget title, else the app folder name. */
export function suggestDashboardTitle(widgetTitle: string | null | undefined, folder: string): string {
  const w = (widgetTitle ?? "").trim();
  const base = w || folder.split("/").filter(Boolean).pop() || "";
  return base.slice(0, 80);
}

// ── .md do vault -> widget (nota inteira, trecho ou slideshow) ──────────────

import { emptyDraft, newWidgetPayload, type Pos, type WidgetDraft } from "./editorModel.ts";

export type MdPublishMode = "whole" | "section" | "slides";

/** File name without folder/extension (default widget title). */
export const mdBaseName = (path: string): string => (path.split("/").pop() ?? path).replace(/\.mdx?$/i, "");

/** Rascunho do widget criado pelo "Publicar em dashboard" de um .md. `section` = ref do md-outline. */
export function mdPublishDraft(mode: MdPublishMode, path: string, section = "", sectionTitle = "", includeChildren = true): WidgetDraft {
  const base = mdBaseName(path);
  if (mode === "slides") return { ...emptyDraft("slides"), path, title: base };
  if (mode === "section") return { ...emptyDraft("note"), path, title: sectionTitle || base, section, includeChildren };
  return { ...emptyDraft("note"), path, title: base };
}

/** POST /widgets body (position on the 1st free row). */
export const mdPublishPayload = (d: WidgetDraft, existing: readonly Pos[]) => newWidgetPayload(d, existing);

/** "One section" requires a chosen excerpt. */
export const mdPublishReady = (mode: MdPublishMode, section: string): boolean => mode !== "section" || !!section;

/** Readable title of an excerpt ref ("A > B#2" -> "B"). */
export const sectionTitleOf = (ref: string): string => (ref.split(" > ").pop() ?? ref).replace(/#\d+$/, "").trim();
