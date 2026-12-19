// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Lógica pura do editor de dashboards (sem React; testada em editorModel.test.mjs). */
import { parseIntervalInput } from "./slidesModel.ts";
import { applyWidgetRefresh, widgetRefreshOf, type WidgetRefresh } from "./refreshModel.ts";

export const COLS = 12;
export const MAX_COORD = 1000;

export interface Pos { x: number; y: number; w: number; h: number }
export interface PosPatch extends Pos { id: string }

export interface EditorWidget extends Pos {
  id: string;
  type: string;
  source?: unknown;
  config: Record<string, unknown>;
}

export type AccessMode = "private" | "public" | "restricted";
export interface Access { mode: AccessMode; groups: string[]; users: string[] }

export interface DashboardDoc {
  id: string;
  title: string;
  slug: string;
  widgets: EditorWidget[];
  access: Access;
  updated_at: string;
  /** Atualização automática por tempo; ausente em core antigo (= "off"). */
  refresh?: string;
}

export interface LayoutEntry extends Pos { i: string; minW: number; minH: number }

const int = (v: unknown, fb: number): number => {
  const n = Math.floor(Number(v));
  return Number.isFinite(n) ? n : fb;
};
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

/** Saneia uma posição: x/w dentro das 12 colunas, y>=0, h>=1. */
export function normPos(p: Partial<Pos>): Pos {
  const x = clamp(int(p.x, 0), 0, COLS - 1);
  return {
    x,
    y: clamp(int(p.y, 0), 0, MAX_COORD),
    w: clamp(int(p.w, 1), 1, COLS - x),
    h: clamp(int(p.h, 1), 1, MAX_COORD),
  };
}

export function widgetsToLayout(ws: readonly (Pos & { id: string })[]): LayoutEntry[] {
  return ws.map((w) => ({ i: w.id, ...normPos(w), minW: 1, minH: 1 }));
}

export function toPositions(items: readonly (Partial<Pos> & { id?: string; i?: string })[]): Record<string, Pos> {
  const out: Record<string, Pos> = {};
  for (const it of items) {
    const id = it.i ?? it.id;
    if (id) out[id] = normPos(it);
  }
  return out;
}

export const samePos = (a: Pos | undefined, b: Pos | undefined): boolean =>
  !!a && !!b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

/** Widgets cuja posição difere do que o servidor já tem (ignora ids que sumiram). */
export function diffPositions(committed: Record<string, Pos>, next: Record<string, Pos>): PosPatch[] {
  const out: PosPatch[] = [];
  for (const [id, p] of Object.entries(next)) {
    if (committed[id] && !samePos(committed[id], p)) out.push({ id, ...p });
  }
  return out;
}

/** Mescla posições do layout nos widgets, preservando o resto. */
export function applyPositions<T extends Pos & { id: string }>(ws: readonly T[], pos: Record<string, Pos>): T[] {
  return ws.map((w) => (pos[w.id] ? { ...w, ...pos[w.id] } : w));
}

/** Alternativa de teclado: setas movem 1 célula; com `resize`, mudam w/h. */
export function nudge(p: Pos, key: string, resize: boolean): Pos {
  const d = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, [number, number]>)[key];
  if (!d) return p;
  return resize
    ? normPos({ ...p, w: p.w + d[0], h: p.h + d[1] })
    : normPos({ ...p, x: clamp(p.x + d[0], 0, COLS - p.w), y: p.y + d[1] });
}

/** Linha livre logo abaixo do último widget. */
export function nextY(ws: readonly Pos[]): number {
  return ws.reduce((m, w) => Math.max(m, w.y + w.h), 0);
}

// ── Salvamento de layout: debounce + otimista + rollback ───────────────────

export interface Timers {
  set: (fn: () => void, ms: number) => unknown;
  clear: (h: unknown) => void;
}
const realTimers: Timers = {
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
};

export interface LayoutSaverOpts {
  delay: number;
  save: (patches: PosPatch[]) => Promise<void>;
  /** Falha: devolve o último estado confirmado pelo servidor para a UI voltar atrás. */
  onRollback: (committed: Record<string, Pos>, err: unknown) => void;
  timers?: Timers;
}

/**
 * A UI aplica a posição na hora (otimista); `push` agenda um único PATCH em lote
 * após `delay` sem novas mudanças. Se falhar, `onRollback` recebe o último estado confirmado.
 */
export function createLayoutSaver(initial: Record<string, Pos>, opts: LayoutSaverOpts) {
  const timers = opts.timers ?? realTimers;
  let committed = { ...initial };
  let pending: Record<string, Pos> | null = null;
  let handle: unknown = null;
  let inflight: Promise<void> = Promise.resolve();

  const run = async (): Promise<void> => {
    handle = null;
    if (!pending) return;
    const next = pending;
    pending = null;
    const patches = diffPositions(committed, next);
    if (!patches.length) return;
    try {
      await opts.save(patches);
      committed = { ...committed, ...next };
    } catch (err) {
      pending = null;
      opts.onRollback({ ...committed }, err);
    }
  };

  return {
    push(next: Record<string, Pos>) {
      pending = next;
      if (handle != null) timers.clear(handle);
      handle = timers.set(() => { inflight = inflight.then(run); }, opts.delay);
    },
    /** Dispara já (ao sair do editor) e espera a gravação terminar. */
    async flush() {
      if (handle != null) { timers.clear(handle); handle = null; inflight = inflight.then(run); }
      await inflight;
    },
    /** Servidor recarregado: nova base confirmada; descarta o que estava agendado. */
    reset(base: Record<string, Pos>) {
      if (handle != null) timers.clear(handle);
      handle = null;
      pending = null;
      committed = { ...base };
    },
    committed: () => ({ ...committed }),
  };
}

// ── Tipos de widget e validação do formulário ─────────────────────────────

export type SourceKind = "path" | "query" | "opt_path" | "none";

export const WIDGET_TYPES: { type: string; source: SourceKind; w: number; h: number }[] = [
  { type: "kpi", source: "query", w: 3, h: 2 },
  { type: "bar", source: "query", w: 6, h: 4 },
  { type: "line", source: "query", w: 6, h: 4 },
  { type: "area", source: "query", w: 6, h: 4 },
  { type: "pie", source: "query", w: 4, h: 4 },
  { type: "donut", source: "query", w: 4, h: 4 },
  { type: "table", source: "query", w: 6, h: 4 },
  { type: "note", source: "path", w: 4, h: 4 },
  { type: "slides", source: "path", w: 6, h: 5 },
  { type: "kanban", source: "path", w: 8, h: 5 },
  { type: "csv", source: "path", w: 6, h: 4 },
  { type: "datatable", source: "path", w: 6, h: 4 },
  { type: "calendar", source: "opt_path", w: 4, h: 4 },
  { type: "image", source: "path", w: 4, h: 3 },
  { type: "text", source: "none", w: 4, h: 2 },
];

export const sourceKind = (type: string): SourceKind => WIDGET_TYPES.find((t) => t.type === type)?.source ?? "none";

export interface WidgetDraft {
  type: string;
  title: string;
  path: string;
  tables: string[];
  query: string;
  text: string;
  refresh: WidgetRefresh;
  /** note: referência do trecho ("" = documento inteiro) e se inclui subseções. */
  section: string;
  includeChildren: boolean;
  /** slides: "auto" | "manual" | segundos (como texto do formulário). */
  interval: string;
  speed: number;
  maxLevel: number;
  includeIntro: boolean;
  /** slides: "auto" agrupa trechos curtos até `targetWords`; "per_heading" = um slide por título. */
  grouping: SlidesGrouping;
  targetWords: number;
}

export type SlidesGrouping = "auto" | "per_heading";
export const TARGET_WORDS_MIN = 40;
export const TARGET_WORDS_MAX = 400;
export const TARGET_WORDS_DEFAULT = 120;
export const SPEED_MIN = 0.5;
export const SPEED_MAX = 2;
const SLIDES_KEYS = ["max_level", "interval", "speed", "include_intro", "grouping", "target_words"] as const;
const SECTION_KEYS = ["section", "include_children"] as const;

const numOr = (v: unknown, fb: number): number => (typeof v === "number" && Number.isFinite(v) ? v : fb);

export function draftFromWidget(w: EditorWidget): WidgetDraft {
  const src = w.source;
  const isObj = !!src && typeof src === "object";
  const o = (isObj ? src : {}) as { tables?: unknown; query?: unknown };
  return {
    type: w.type,
    title: typeof w.config.title === "string" ? w.config.title : "",
    path: typeof src === "string" ? src : "",
    tables: Array.isArray(o.tables) ? o.tables.map(String) : [],
    query: typeof o.query === "string" ? o.query : "",
    text: typeof w.config.text === "string" ? w.config.text : "",
    refresh: widgetRefreshOf(w.config),
    section: typeof w.config.section === "string" ? w.config.section : "",
    includeChildren: w.config.include_children !== false,
    interval: w.config.interval === "manual" ? "manual" : typeof w.config.interval === "number" ? String(w.config.interval) : "auto",
    speed: numOr(w.config.speed, 1),
    maxLevel: numOr(w.config.max_level, 6),
    includeIntro: w.config.include_intro !== false,
    grouping: w.config.grouping === "per_heading" ? "per_heading" : "auto",
    targetWords: numOr(w.config.target_words, TARGET_WORDS_DEFAULT),
  };
}

export const emptyDraft = (type = "kpi"): WidgetDraft => ({ type, title: "", path: "", tables: [], query: "", text: "", refresh: "inherit",
  section: "", includeChildren: true, interval: "auto", speed: 1, maxLevel: 6, includeIntro: true,
  grouping: "auto", targetWords: TARGET_WORDS_DEFAULT,
});

const SELECT_RE = /^\s*(select|with)\b/i;

/** Chaves i18n de erro (o servidor revalida tudo; isto só evita o round-trip óbvio). */
export function validateDraft(d: WidgetDraft): string[] {
  const errs: string[] = [];
  const kind = sourceKind(d.type);
  if (!WIDGET_TYPES.some((t) => t.type === d.type)) errs.push("dashboards.editor.err.type");
  if (kind === "path" && !d.path.trim()) errs.push("dashboards.editor.err.path");
  if (kind === "query") {
    if (!d.tables.length) errs.push("dashboards.editor.err.tables");
    if (!d.query.trim()) errs.push("dashboards.editor.err.query");
    else if (!SELECT_RE.test(d.query)) errs.push("dashboards.editor.err.select");
  }
  if (d.type === "slides") {
    if (parseIntervalInput(d.interval) === null) errs.push("dashboards.editor.err.interval");
    if (!(d.speed >= SPEED_MIN && d.speed <= SPEED_MAX)) errs.push("dashboards.editor.err.speed");
    if (!Number.isInteger(d.maxLevel) || d.maxLevel < 1 || d.maxLevel > 6) errs.push("dashboards.editor.err.maxLevel");
    if (d.grouping === "auto" && (!Number.isInteger(d.targetWords) || d.targetWords < TARGET_WORDS_MIN || d.targetWords > TARGET_WORDS_MAX)) errs.push("dashboards.editor.err.targetWords");
  }
  return errs;
}

/** Corpo para POST/PATCH do widget. `merge` preserva chaves de config que o formulário não edita. */
export function draftToPayload(d: WidgetDraft, merge: Record<string, unknown> = {}): { type: string; source?: unknown; config: Record<string, unknown> } {
  const config: Record<string, unknown> = applyWidgetRefresh(merge, d.refresh ?? "inherit");
  if (d.title.trim()) config.title = d.title.trim(); else delete config.title;
  if (d.type === "text") { if (d.text) config.text = d.text; else delete config.text; }
  for (const k of d.type === "slides" ? [] : SLIDES_KEYS) delete config[k];
  for (const k of d.type === "note" ? [] : SECTION_KEYS) delete config[k];
  if (d.type === "slides") {
    config.max_level = d.maxLevel;
    config.interval = parseIntervalInput(d.interval) ?? "auto";
    config.speed = d.speed;
    config.include_intro = d.includeIntro;
    config.grouping = d.grouping;
    if (d.grouping === "auto") config.target_words = d.targetWords; else delete config.target_words;
  }
  if (d.type === "note") {
    if (d.section.trim()) { config.section = d.section; config.include_children = d.includeChildren; }
    else for (const k of SECTION_KEYS) delete config[k];
  }
  const kind = sourceKind(d.type);
  const out: { type: string; source?: unknown; config: Record<string, unknown> } = { type: d.type, config };
  if (kind === "path") out.source = d.path.trim();
  else if (kind === "opt_path") out.source = d.path.trim() || null;
  else if (kind === "query") out.source = { tables: d.tables, query: d.query.trim() };
  else out.source = null;
  return out;
}

/** Novo widget: tamanho padrão do tipo, na primeira linha livre. */
export function newWidgetPayload(d: WidgetDraft, existing: readonly Pos[]) {
  const t = WIDGET_TYPES.find((x) => x.type === d.type);
  const base = draftToPayload(d);
  if (base.source === null) delete base.source;
  return { ...base, x: 0, y: nextY(existing), w: t?.w ?? 4, h: t?.h ?? 3 };
}

// ── Publicação ────────────────────────────────────────────────────────────

export const ACCESS_MODES: AccessMode[] = ["private", "public", "restricted"];

export function validateAccess(a: Access): string[] {
  if (a.mode === "restricted" && !a.groups.length && !a.users.length) return ["dashboards.publish.err.restricted"];
  return [];
}

export const accessBody = (a: Access) => ({
  mode: a.mode,
  groups: a.mode === "restricted" ? a.groups : [],
  users: a.mode === "restricted" ? a.users : [],
});

/** Chave i18n para uma falha de publicar/despublicar; null = usar a mensagem do servidor. */
export function publishErrorKey(status: number, detail: unknown): string | null {
  const text = typeof detail === "string" ? detail : "";
  const code = detail && typeof detail === "object" ? String((detail as { code?: unknown }).code ?? "") : "";
  if (status === 403 || code === "feature_disabled" || text.includes("feature_disabled")) return "dashboards.publish.err.disabled";
  if (code === "slug_taken") return "dashboards.publish.err.slug";
  if (code === "forbidden") return "dashboards.publish.err.forbidden";
  if (code === "unauthorized") return "dashboards.publish.err.unauthorized";
  if (code === "network_error") return "dashboards.publish.err.network";
  if (code === "payload_too_large") return "dashboards.publish.err.large";
  if (status === 502) return "dashboards.publish.err.gateway";
  if (status === 409) return "dashboards.publish.err.invalid";
  return null;
}

export const dashboardPath = (slug: string, tv = false) => `/d/${encodeURIComponent(slug)}${tv ? "?tv=1" : ""}`;
export const dashboardUrl = (origin: string, slug: string, tv = false) => `${origin.replace(/\/$/, "")}${dashboardPath(slug, tv)}`;

/** Contexto enviado ao agente na 1ª mensagem do chat do editor. */
export function chatContext(d: Pick<DashboardDoc, "id" | "slug" | "title">): string {
  return [
    `[Contexto: o usuário está editando o dashboard "${d.title}" (id: ${d.id}, slug: ${d.slug}).`,
    `Use a tool dashboard_publish_manage com esse id para alterar, publicar ou despublicar; o editor recarrega após o seu turno.]`,
  ].join(" ");
}
