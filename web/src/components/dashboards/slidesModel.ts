// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Lógica pura do widget `slides` (sem React; testada em slidesModel.test.mjs). */

export type SlideKind = "text" | "table" | "chart" | "diagram";
export type SlidesInterval = "auto" | "manual" | number;

/** Slide de texto unido (3+ seções seguidas): um bloco por seção, `paragraphs` é o peso. */
export interface SlideBlock { title: string; markdown: string; paragraphs: number; kind?: SlideKind }

export interface Slide {
  id: string;
  title: string;
  /** 0 = introdução (texto antes do 1º título). */
  level: number;
  part: number;
  parts: number;
  kind: SlideKind;
  markdown: string;
  /** Segundos; 0 quando o intervalo é manual. */
  duration: number;
  blocks?: SlideBlock[];
}

const KINDS: SlideKind[] = ["text", "table", "chart", "diagram"];
const num = (v: unknown, fb: number): number => {
  const n = Number(v);
  return Number.isFinite(n) ? n : fb;
};

function parseBlocks(raw: unknown): SlideBlock[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const out = raw.flatMap((r): SlideBlock[] => {
    if (!r || typeof r !== "object") return [];
    const b = r as Record<string, unknown>;
    if (typeof b.markdown !== "string") return [];
    return [{
      title: typeof b.title === "string" ? b.title : "",
      markdown: b.markdown,
      paragraphs: Math.max(1, Math.floor(num(b.paragraphs, 1))),
      ...(KINDS.includes(b.kind as SlideKind) ? { kind: b.kind as SlideKind } : {}),
    }];
  });
  return out.length > 1 ? out : undefined;
}

/** Saneia `data.slides` do snapshot (ignora entradas sem id). */
export function parseSlides(raw: unknown): Slide[] {
  if (!Array.isArray(raw)) return [];
  const out: Slide[] = [];
  for (const r of raw) {
    if (!r || typeof r !== "object") continue;
    const s = r as Record<string, unknown>;
    if (typeof s.id !== "string" || !s.id) continue;
    out.push({
      id: s.id,
      title: typeof s.title === "string" ? s.title : "",
      level: Math.min(6, Math.max(0, Math.floor(num(s.level, 1)))),
      part: Math.max(1, Math.floor(num(s.part, 1))),
      parts: Math.max(1, Math.floor(num(s.parts, 1))),
      kind: KINDS.includes(s.kind as SlideKind) ? (s.kind as SlideKind) : "text",
      markdown: typeof s.markdown === "string" ? s.markdown : "",
      duration: Math.max(0, num(s.duration, 0)),
      blocks: parseBlocks(s.blocks),
    });
  }
  return out;
}

export const isManual = (interval: unknown): boolean => interval === "manual";

/** Mesma fórmula do core para texto (~300 ppm), usada só quando o slide vem sem duração no modo TV. */
export function estimateDuration(s: Pick<Slide, "kind" | "markdown">): number {
  if (s.kind !== "text") return 8;
  const words = (s.markdown.match(/\S+/g) ?? []).length;
  return Math.min(40, Math.max(5, 3 + words / 5));
}

/**
 * Segundos que o slide fica na tela; 0 = sem timer (manual).
 * Na TV é sempre automático: sem `duration`, usa a estimativa.
 */
export function slideDuration(s: Slide, interval: unknown, tv: boolean): number {
  if (isManual(interval) && !tv) return 0;
  return s.duration > 0 ? s.duration : estimateDuration(s);
}

/** Próximo índice (circular). */
export const nextIndex = (i: number, n: number): number => (n <= 0 ? 0 : (i + 1) % n);
export const prevIndex = (i: number, n: number): number => (n <= 0 ? 0 : (i - 1 + n) % n);

/**
 * Posição no novo conjunto: mesmo `id` se ainda existe; senão o slide anterior/seguinte
 * mais próximo (do antigo) que sobreviveu; senão o índice limitado ao tamanho.
 */
export function preserveIndex(prev: readonly Pick<Slide, "id">[], idx: number, next: readonly Pick<Slide, "id">[]): number {
  if (!next.length) return 0;
  const pos = new Map(next.map((s, i) => [s.id, i]));
  for (let d = 0; d < prev.length; d++) {
    for (const j of d === 0 ? [idx] : [idx + d, idx - d]) {
      const id = prev[j]?.id;
      if (id !== undefined && pos.has(id)) return pos.get(id)!;
    }
  }
  return Math.min(Math.max(0, idx), next.length - 1);
}

/** Segundos restantes (>= 0). */
export const remainingSeconds = (durationS: number, elapsedMs: number): number =>
  Math.max(0, durationS - elapsedMs / 1000);

/** Fração 0..1 do tempo do slide já decorrida (0 sem timer). */
export const progressFraction = (durationS: number, elapsedMs: number): number =>
  durationS > 0 ? Math.min(1, Math.max(0, elapsedMs / (durationS * 1000))) : 0;

/** Soma `dtMs` ao tempo decorrido; ao esgotar, avança (circular) e zera. Pausado/manual não conta. */
export function tick(
  st: { idx: number; elapsed: number },
  dtMs: number,
  durationS: number,
  n: number,
  paused: boolean,
): { idx: number; elapsed: number } {
  if (paused || durationS <= 0 || n <= 0) return st;
  const elapsed = st.elapsed + dtMs;
  if (elapsed >= durationS * 1000) return { idx: nextIndex(st.idx, n), elapsed: 0 };
  return { idx: st.idx, elapsed };
}

/** Classe de tamanho do título: nível 1 maior, 6 menor; intro sem título. */
export const titleSizeClass = (level: number): string => `lvl-${Math.min(6, Math.max(1, level || 1))}`;

/** Chave i18n do intervalo do formulário -> valor de config; null = inválido. */
export function parseIntervalInput(v: string): SlidesInterval | null {
  if (v === "auto" || v === "manual") return v;
  const n = Math.floor(Number(v));
  return Number.isFinite(n) && n >= 5 && n <= 300 ? n : null;
}

export interface OutlineSection { level: number; title: string; ref: string; ordinal: number; words: number }

/** Saneia `sections` do md-outline. */
export function parseOutline(raw: unknown): OutlineSection[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((r): OutlineSection[] => {
    if (!r || typeof r !== "object") return [];
    const o = r as Record<string, unknown>;
    if (typeof o.ref !== "string" || !o.ref) return [];
    return [{
      level: Math.min(6, Math.max(1, Math.floor(num(o.level, 1)))),
      title: typeof o.title === "string" ? o.title : o.ref,
      ref: o.ref,
      ordinal: Math.max(1, Math.floor(num(o.ordinal, 1))),
      words: Math.max(0, Math.floor(num(o.words, 0))),
    }];
  });
}
