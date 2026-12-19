// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Helpers puros do diálogo de modelo: conversão estrelas <-> nota 0..1 e
// aplicação (como rascunho) de uma sugestão do catálogo ao formulário.

import { fmtNumber, t, type I18nKey } from "../../i18n";
import { REASONING_LEVELS, type ReasoningLevel, type SuggestMatch } from "../../apiModels";

export const STAR_MAX = 5;

/** Valor guardado (0..1) → estrelas 1..5; null/undefined/NaN = não avaliado. */
export function starsFromValue(v: number | null | undefined): number | null {
  if (v == null || typeof v !== "number" || !Number.isFinite(v)) return null;
  return Math.min(STAR_MAX, Math.max(1, Math.round(v * STAR_MAX)));
}

/** Estrelas 1..5 → nota 0..1 (n/5, sem ruído de ponto flutuante). */
export function valueFromStars(n: number): number {
  const s = Math.min(STAR_MAX, Math.max(1, Math.round(n)));
  return Math.round((s / STAR_MAX) * 100) / 100;
}

/** Rótulo da nota (1..5 estrelas). */
export function starMeaning(n: number): string {
  return t(`admin.stars.meaning.${n}` as I18nKey);
}

export type SuggestedField =
  | "input_price"
  | "output_price"
  | "cached_input_price"
  | "context_window"
  | "vision"
  | "reasoning_levels";

export type SuggestDraft = {
  input_price: string;
  output_price: string;
  cached_input_price: string;
  context_window: string;
  vision: boolean;
  reasoning_levels: ReasoningLevel[];
};

/** Campos do rascunho que a sugestão altera (nunca qualidade). */
export function draftFromSuggestion(
  m: SuggestMatch,
): { values: Partial<SuggestDraft>; fields: SuggestedField[] } {
  const values: Partial<SuggestDraft> = {};
  const fields: SuggestedField[] = [];
  if (m.input_price != null) {
    values.input_price = String(m.input_price);
    fields.push("input_price");
  }
  if (m.output_price != null) {
    values.output_price = String(m.output_price);
    fields.push("output_price");
  }
  if (m.cached_input_price != null) {
    values.cached_input_price = String(m.cached_input_price);
    fields.push("cached_input_price");
  }
  if (m.context_window != null && m.context_window >= 1024 && m.context_window <= 10_000_000) {
    values.context_window = String(Math.round(m.context_window));
    fields.push("context_window");
  }
  if (m.vision != null) {
    values.vision = m.vision;
    fields.push("vision");
  }
  if (m.reasoning_levels.length > 0) {
    values.reasoning_levels = REASONING_LEVELS.filter((l) => m.reasoning_levels.includes(l));
    fields.push("reasoning_levels");
  }
  return { values, fields };
}

function fmtPrice(n: number): string {
  return fmtNumber(n, { maximumFractionDigits: 4 });
}

function fmtCtx(n: number): string {
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)}M`;
  return `${Math.round(n / 1000)}k`;
}

/** "US$ 3/15 por M · contexto 200k · visão · raciocínio" */
export function summarizeMatch(m: SuggestMatch): string {
  const parts: string[] = [];
  if (m.input_price != null || m.output_price != null) {
    const i = m.input_price != null ? fmtPrice(m.input_price) : "?";
    const o = m.output_price != null ? fmtPrice(m.output_price) : "?";
    parts.push(t("admin.suggest.pricePerM", { i, o }));
  }
  if (m.context_window != null) parts.push(t("admin.suggest.context", { v: fmtCtx(m.context_window) }));
  if (m.vision) parts.push(t("admin.suggest.vision"));
  if (m.reasoning_levels.length > 0) parts.push(t("admin.suggest.reasoning"));
  return parts.join(" · ") || t("admin.suggest.noDetails");
}
