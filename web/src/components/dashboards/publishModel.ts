// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Lógica pura do "Publicar em dashboard" (widget de app -> dashboard).

/** Título sugerido para um dashboard novo: título do widget, senão o nome da pasta do app. */
export function suggestDashboardTitle(widgetTitle: string | null | undefined, folder: string): string {
  const w = (widgetTitle ?? "").trim();
  const base = w || folder.split("/").filter(Boolean).pop() || "";
  return base.slice(0, 80);
}

// ── .md do vault -> widget (nota inteira, trecho ou slideshow) ──────────────

import { emptyDraft, newWidgetPayload, type Pos, type WidgetDraft } from "./editorModel.ts";

export type MdPublishMode = "whole" | "section" | "slides";

/** Nome do arquivo sem pasta/extensão (título padrão do widget). */
export const mdBaseName = (path: string): string => (path.split("/").pop() ?? path).replace(/\.mdx?$/i, "");

/** Rascunho do widget criado pelo "Publicar em dashboard" de um .md. `section` = ref do md-outline. */
export function mdPublishDraft(mode: MdPublishMode, path: string, section = "", sectionTitle = "", includeChildren = true): WidgetDraft {
  const base = mdBaseName(path);
  if (mode === "slides") return { ...emptyDraft("slides"), path, title: base };
  if (mode === "section") return { ...emptyDraft("note"), path, title: sectionTitle || base, section, includeChildren };
  return { ...emptyDraft("note"), path, title: base };
}

/** Corpo do POST /widgets (posição na 1ª linha livre). */
export const mdPublishPayload = (d: WidgetDraft, existing: readonly Pos[]) => newWidgetPayload(d, existing);

/** "Uma seção" exige um trecho escolhido. */
export const mdPublishReady = (mode: MdPublishMode, section: string): boolean => mode !== "section" || !!section;

/** Título legível de um ref de trecho ("A > B#2" -> "B"). */
export const sectionTitleOf = (ref: string): string => (ref.split(" > ").pop() ?? ref).replace(/#\d+$/, "").trim();
