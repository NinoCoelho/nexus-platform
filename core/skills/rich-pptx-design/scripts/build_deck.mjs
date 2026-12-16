#!/usr/bin/env node
// build_deck.mjs — outline.json + marca (brand-kit) -> .pptx editável (pptxgenjs).
//   node build_deck.mjs outline.json -o deck.pptx [--brand NOME]
// Determinístico: mesmo outline + mesma marca => mesmo XML de slides. Corrija o OUTLINE e refaça o build;
// nunca remende o .pptx gerado. Layouts: ver schema/outline.schema.json e references/layouts.md.
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { readFileSync, existsSync } from "node:fs";
import { dirname, resolve, isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
function loadPptx() {
  try { return require("pptxgenjs"); } catch {}
  try {
    const root = execFileSync("npm", ["root", "-g"], { encoding: "utf8" }).trim();
    return createRequire(root + "/").call(null, "pptxgenjs");
  } catch { fail("pptxgenjs não encontrado. Instale: npm install -g pptxgenjs"); }
}
function fail(msg) { console.error("ERRO: " + msg); process.exit(1); }

// ---------- args ----------
const argv = process.argv.slice(2);
let outlinePath = null, outPath = "deck.pptx", brandName = null;
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === "-o") outPath = argv[++i];
  else if (argv[i] === "--brand") brandName = argv[++i];
  else if (!outlinePath) outlinePath = argv[i];
}
if (!outlinePath) fail("uso: build_deck.mjs outline.json -o deck.pptx [--brand NOME]");
const outline = JSON.parse(readFileSync(outlinePath, "utf8"));
const baseDir = dirname(resolve(outlinePath));
brandName = brandName || outline.brand || null;

// ---------- marca ----------
function brandTokens() {
  const script = resolve(HERE, "../../brand-kit/scripts/brand.py");
  const args = ["-I", script, "tokens"].concat(brandName ? ["--brand", brandName] : []);
  try { return JSON.parse(execFileSync("python3", args, { encoding: "utf8" })); }
  catch (e) { fail("brand-kit indisponível (" + script + "): " + (e.stderr || e.message)); }
}
const B = brandTokens();
const C = B.colors, HF = B.fonts.heading, BF = B.fonts.body;
const PAL = B.chart_palette;
const pathOf = (p) => (p ? (isAbsolute(p) ? p : resolve(baseDir, p)) : null);
const LOGO_L = B.logo.light_bg && existsSync(B.logo.light_bg) ? B.logo.light_bg : null;
const LOGO_D = B.logo.dark_bg && existsSync(B.logo.dark_bg) ? B.logo.dark_bg : null;

// ---------- imagens ----------
function imgSize(path) { // PNG/JPEG/GIF: dimensões nativas (para manter a proporção)
  const b = readFileSync(path);
  if (b.toString("ascii", 1, 4) === "PNG") return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
  if (b.toString("ascii", 0, 3) === "GIF") return { w: b.readUInt16LE(6), h: b.readUInt16LE(8) };
  if (b[0] === 0xff && b[1] === 0xd8) {
    let i = 2;
    while (i < b.length) {
      if (b[i] !== 0xff) { i++; continue; }
      const m = b[i + 1];
      if (m >= 0xc0 && m <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(m)) return { h: b.readUInt16BE(i + 5), w: b.readUInt16BE(i + 7) };
      i += 2 + b.readUInt16BE(i + 2);
    }
  }
  return null;
}
function placeImage(s, img, box) { // "contain": cabe inteira na caixa, centralizada; fit:"cover" recorta (fotos)
  const path = pathOf(img.path), dim = imgSize(path);
  if (!dim) fail(`imagem ilegível ou formato não suportado (use PNG ou JPEG): ${img.path}`);
  const ar = dim.w / dim.h, cover = img.fit === "cover";
  let w = box.w, h = box.w / ar;
  if (cover ? h < box.h : h > box.h) { h = box.h; w = box.h * ar; }
  const opts = { path, altText: img.alt, objectName: "image" };
  if (cover) s.addImage({ ...opts, x: box.x, y: box.y, w, h, sizing: { type: "cover", w: box.w, h: box.h } }); // w,h = imagem inteira; sizing = área visível
  else s.addImage({ ...opts, x: box.x + (box.w - w) / 2, y: box.y + (box.h - h) / 2, w, h });
  return ar;
}

// ---------- validação (erros que ensinam) ----------
const LAYOUTS = {
  cover: { need: ["title"], opt: ["subtitle", "meta"] },
  section: { need: ["title"], opt: ["subtitle", "number"] },
  bullets: { need: ["title", "bullets"], opt: ["image", "note"], max: { bullets: 5 } },
  cards: { need: ["title", "items"], opt: ["takeaway"], range: { items: [2, 4] } },
  two_col: { alias: "cards" },
  kpis: { need: ["title", "items"], opt: ["takeaway"], range: { items: [2, 4] } },
  chart: { need: ["title", "chart", "takeaway"], opt: [] },
  table: { need: ["title", "columns", "rows"], opt: ["note"], max: { rows: 8 } },
  timeline: { need: ["title", "items"], opt: ["takeaway"], range: { items: [3, 5] } },
  callout: { need: ["title", "claim", "bullets"], opt: [], max: { bullets: 4 } },
  agenda: { need: ["title", "items"], opt: ["active"], range: { items: [3, 6] } },
  big_stat: { need: ["title", "value", "label", "text"], opt: ["source"] },
  process: { need: ["title", "items"], opt: ["takeaway"], range: { items: [3, 4] } },
  quote: { need: ["title", "quote", "author"], opt: ["role"] },
  split: { need: ["title", "image"], opt: ["bullets", "text"], max: { bullets: 4 } },
  closing: { need: ["title"], opt: ["subtitle", "bullets", "meta"], max: { bullets: 4 } },
};
const FILLER = /lorem|ipsum|key readout|table index|click to add|\bTBD\b|\bXXX\b|texto aqui|título aqui/i;
function validate(o) {
  const errs = [];
  if (!o.title) errs.push("outline.title é obrigatório");
  if (!Array.isArray(o.slides) || !o.slides.length) errs.push("outline.slides precisa ser uma lista não vazia");
  (o.slides || []).forEach((s, i) => {
    const at = `slides[${i}]`;
    let name = s.layout; let spec = LAYOUTS[name];
    if (!spec) { errs.push(`${at}: layout "${name}" desconhecido. Válidos: ${Object.keys(LAYOUTS).filter(k => !LAYOUTS[k].alias).join(", ")}`); return; }
    if (spec.alias) spec = LAYOUTS[spec.alias];
    for (const k of spec.need) if (s[k] == null || s[k] === "" || (Array.isArray(s[k]) && !s[k].length))
      errs.push(`${at} (${name}): campo obrigatório "${k}" ausente. Campos: ${spec.need.join(", ")}${spec.opt.length ? " | opcionais: " + spec.opt.join(", ") : ""}`);
    for (const [k, [lo, hi]] of Object.entries(spec.range || {})) if (Array.isArray(s[k]) && (s[k].length < lo || s[k].length > hi))
      errs.push(`${at} (${name}): "${k}" deve ter ${lo}–${hi} itens (tem ${s[k].length}). Divida em dois slides se precisar de mais.`);
    for (const [k, mx] of Object.entries(spec.max || {})) if (Array.isArray(s[k]) && s[k].length > mx)
      errs.push(`${at} (${name}): "${k}" tem ${s[k].length} itens; máximo ${mx}. Divida em dois slides ou corte.`);
    if (s.image && !s.image.alt) errs.push(`${at}: imagem sem "alt" (texto alternativo obrigatório)`);
    if (s.image && !existsSync(pathOf(s.image.path) || "")) errs.push(`${at}: imagem não encontrada: ${s.image.path}`);
    else if (s.image && !/\.(png|jpe?g|gif)$/i.test(s.image.path)) errs.push(`${at}: imagem "${s.image.path}" precisa ser PNG ou JPEG (converta SVG antes; o diagram-maker gera PNG)`);
    const blob = JSON.stringify(s);
    if (FILLER.test(blob)) errs.push(`${at}: texto de enchimento/placeholder detectado (${blob.match(FILLER)[0]}). Escreva o conteúdo real.`);
    if (name === "chart" && s.chart) {
      const c = s.chart; if (!["bar", "line", "pie", "doughnut"].includes(c.type)) errs.push(`${at}: chart.type deve ser bar|line|pie|doughnut`);
      if (!Array.isArray(c.series) || !c.series.length) errs.push(`${at}: chart.series vazio`);
      else for (const se of c.series) if (!se.labels || !se.values || se.labels.length !== se.values.length) errs.push(`${at}: série "${se.name}" com labels/values de tamanhos diferentes`);
    }
    if (name === "table" && Array.isArray(s.rows)) s.rows.forEach((r, j) => { if (r.length !== (s.columns || []).length) errs.push(`${at}: linha ${j} tem ${r.length} células; a tabela tem ${(s.columns || []).length} colunas`); });
  });
  if (errs.length) { console.error("Outline inválido:\n - " + errs.join("\n - ")); process.exit(1); }
}
validate(outline);

// ---------- deck + mestres ----------
const pptxgen = loadPptx();
const p = new pptxgen();
p.layout = "LAYOUT_16x9"; // 10 x 5.625 in
p.title = outline.title; p.author = outline.author || ""; p.company = outline.company || "";
const W = 10, H = 5.625, M = 0.6, CT = 1.6, CB = 4.95; // margem, topo e base da área de conteúdo
const TXT = C.text, MUTE = C.muted;
const num = { x: 9.0, y: 5.2, w: 0.45, h: 0.28, fontFace: BF, fontSize: 9, color: MUTE, align: "right" };
p.defineSlideMaster({ title: "CONTENT", background: { color: C.background },
  objects: [{ rect: { x: 0, y: 0, w: 0.16, h: H, fill: { color: C.primary } } }]
    .concat(LOGO_L ? [{ image: { x: 8.55, y: 0.38, w: 0.85, h: 0.34, path: LOGO_L, sizing: { type: "contain", w: 0.85, h: 0.34 } } }] : []),
  slideNumber: num });
p.defineSlideMaster({ title: "DARK", background: { color: C.primary },
  objects: [{ rect: { x: M, y: 3.35, w: 1.1, h: 0.07, fill: { color: C.accent } } }]
    .concat(LOGO_D ? [{ image: { x: M, y: 0.5, w: 1.3, h: 0.5, path: LOGO_D, sizing: { type: "contain", w: 1.3, h: 0.5 } } }] : []) });

// ---------- helpers ----------
const lum = (hex) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const r = parseInt(hex.slice(0, 2), 16), g = parseInt(hex.slice(2, 4), 16), b = parseInt(hex.slice(4, 6), 16);
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
const onColor = (bg) => (lum(bg) > 0.4 ? C.text : "FFFFFF");
function text(s, str, o) { s.addText(str, { margin: 0, fontFace: BF, color: TXT, valign: "top", ...o }); }
function footer(s, x = M, w = 7.5) { if (outline.footer) text(s, outline.footer, { x, y: 5.22, w, h: 0.25, fontSize: 9, color: MUTE, objectName: "footer" }); }
function title(s, str) {
  const n = str.length, size = n <= 48 ? 28 : n <= 70 ? 26 : 24;
  text(s, str, { x: M, y: 0.38, w: 7.8, h: 0.95, fontFace: HF, fontSize: size, bold: true, color: C.primary, objectName: "title" });
}
function card(s, x, y, w, h, accent, name) {
  s.addShape(p.ShapeType.rect, { x, y, w, h, fill: { color: "FFFFFF" }, line: { color: "D9E0EA", width: 1 }, objectName: "decor:" + name });
  s.addShape(p.ShapeType.rect, { x, y, w, h: 0.07, fill: { color: accent }, line: { color: accent }, objectName: "decor:" + name + "-bar" });
}
const bulletsOf = (arr, extra = {}) => arr.map((b, i) => ({ text: b, options: { bullet: { indent: 16 }, breakLine: i < arr.length - 1, ...extra } }));
const ACC = [C.secondary, C.accent, C.primary, PAL[4] || C.secondary];
const fitSize = (str, w, sizes) => sizes.find((sz) => str.length * 0.6 * sz / 72 <= w) || sizes[sizes.length - 1];

// ---------- layouts ----------
const L = {
  cover(s, d) {
    text(s, d.title, { x: M, y: 1.35, w: 8.2, h: 1.9, fontFace: HF, fontSize: d.title.length > 60 ? 34 : 40, bold: true, color: "FFFFFF", valign: "bottom", objectName: "title" });
    if (d.subtitle) text(s, d.subtitle, { x: M, y: 3.6, w: 8, h: 0.6, fontSize: 20, color: "DCE6F2", objectName: "subtitle" });
    const meta = d.meta || [outline.author, outline.date].filter(Boolean).join(" · ");
    if (meta) text(s, meta, { x: M, y: 4.6, w: 8, h: 0.35, fontSize: 14, color: "B7C7DA", objectName: "caption" });
  },
  section(s, d) {
    if (d.number) text(s, String(d.number), { x: M, y: 1.3, w: 3, h: 0.9, fontFace: HF, fontSize: 48, bold: true, color: C.accent, objectName: "kicker" });
    text(s, d.title, { x: M, y: 2.0, w: 8.2, h: 1.2, fontFace: HF, fontSize: 36, bold: true, color: "FFFFFF", valign: "bottom", objectName: "title" });
    if (d.subtitle) text(s, d.subtitle, { x: M, y: 3.6, w: 8, h: 0.8, fontSize: 18, color: "DCE6F2", objectName: "subtitle" });
  },
  bullets(s, d) {
    title(s, d.title);
    const dim = d.image ? imgSize(pathOf(d.image.path)) : null, wide = dim && dim.w / dim.h > 2.2; // diagrama largo: abaixo do texto
    const w = d.image && !wide ? 4.9 : 8.8;
    const size = d.image ? 18 : ({ 1: 28, 2: 26, 3: 24, 4: 22 }[d.bullets.length] || 20);
    const th = wide ? 1.6 : CB - CT;
    text(s, bulletsOf(d.bullets, { paraSpaceAfter: wide ? 6 : 18 }), { x: M, y: CT, w, h: th, fontSize: wide ? 16 : size, valign: wide ? "top" : "middle", objectName: "body" });
    if (d.image) placeImage(s, d.image, wide ? { x: M, y: CT + th + 0.1, w: W - 2 * M, h: CB - CT - th - 0.1 } : { x: 5.8, y: CT, w: 3.6, h: CB - CT });
    if (d.note) text(s, d.note, { x: M, y: 4.72, w: 8.8, h: 0.3, fontSize: 11, color: MUTE, objectName: "caption" });
  },
  cards(s, d) {
    title(s, d.title);
    const n = d.items.length, gap = 0.25, w = (W - 2 * M - gap * (n - 1)) / n;
    const fs = { 2: 18, 3: 16, 4: 14 }[n], avail = d.takeaway ? 2.75 : CB - CT;
    const widest = Math.max(...d.items.map((it) => it.heading.length));
    const hs = [fs + 4, fs + 2, fs, fs - 2].find((sz) => widest * 0.6 * sz / 72 <= w - 0.5) || fs - 2;
    const hl = widest * 0.6 * hs / 72 <= w - 0.5 ? 1 : 2, hh = (hs * 1.3 * hl) / 72;
    const lines = (it) => (it.bullets || [it.text]).reduce((a, b) => a + Math.max(1, Math.ceil((b.length * 0.5 * fs) / 72 / (w - 0.75))), 0);
    const est = Math.max(...d.items.map((it) => 0.3 + hh + 0.3 + (lines(it) * fs * 1.25 + (it.bullets ? it.bullets.length : 1) * 9) / 72 + 0.3));
    const h = Math.min(avail, Math.max(est, 2.6)), y0 = CT + (d.takeaway ? 0 : (avail - h) / 2);
    d.items.forEach((it, i) => {
      const x = M + i * (w + gap), acc = ACC[i % ACC.length];
      card(s, x, y0, w, h, acc, "card" + i);
      text(s, it.heading, { x: x + 0.25, y: y0 + 0.28, w: w - 0.5, h: hh, fontFace: HF, fontSize: hs, bold: true, color: C.primary, objectName: "card-title" });
      const body = it.bullets ? bulletsOf(it.bullets, { paraSpaceAfter: 9 }) : it.text;
      const by = y0 + 0.28 + hh + 0.2;
      text(s, body, { x: x + 0.25, y: by, w: w - 0.5, h: y0 + h - by - 0.2, fontSize: fs, objectName: "body" });
    });
    if (d.takeaway) takeaway(s, d.takeaway, y0 + h + 0.2);
  },
  kpis(s, d) {
    title(s, d.title);
    const n = d.items.length, gap = 0.25, w = (W - 2 * M - gap * (n - 1)) / n;
    const h = d.takeaway ? 2.75 : 3.0, y = CT + (d.takeaway ? 0 : 0.2);
    const size = Math.min(...d.items.map((it) => fitSize(it.value, w - 0.3, [44, 36, 30, 26, 22])));
    d.items.forEach((it, i) => {
      const x = M + i * (w + gap);
      card(s, x, y, w, h, ACC[i % ACC.length], "kpi" + i);
      text(s, it.value, { x: x + 0.15, y: y + 0.45, w: w - 0.3, h: 0.9, fontFace: HF, fontSize: size, bold: true, color: C.primary, align: "center", valign: "middle", wrap: false, objectName: "kpi-value" });
      text(s, it.label, { x: x + 0.15, y: y + 1.5, w: w - 0.3, h: 0.55, fontSize: 15, bold: true, align: "center", objectName: "kpi-label" });
      if (it.delta) text(s, it.delta, { x: x + 0.15, y: y + 2.1, w: w - 0.3, h: 0.4, fontSize: 13, color: it.bad ? C.danger : C.secondary, align: "center", objectName: "kpi-delta" });
    });
    if (d.takeaway) takeaway(s, d.takeaway, y + h + 0.2);
  },
  chart(s, d) {
    title(s, d.title);
    const c = d.chart, types = { bar: p.charts.BAR, line: p.charts.LINE, pie: p.charts.PIE, doughnut: p.charts.DOUGHNUT };
    const data = c.series.map((se) => ({ name: se.name, labels: se.labels, values: se.values }));
    const o = { x: M, y: CT - 0.05, w: 5.7, h: CB - CT + 0.05, chartColors: c.series.length > 1 || c.type === "pie" || c.type === "doughnut" ? PAL.slice(0, Math.max(c.series.length, c.series[0].labels.length)) : [C.secondary], showLegend: c.series.length > 1 || c.type === "pie" || c.type === "doughnut",
      legendPos: "b", legendFontSize: 12, legendFontFace: BF, catAxisLabelFontSize: 12, valAxisLabelFontSize: 11, catAxisLabelFontFace: BF, valAxisLabelFontFace: BF,
      valGridLine: { color: "E2E8F0", size: 0.5 }, showValue: c.type !== "line" || c.series.length === 1, dataLabelFontSize: 12, dataLabelFontFace: BF, dataLabelFormatCode: c.format || "General", objectName: "chart" };
    if (c.type === "bar") { o.barDir = c.horizontal ? "bar" : "col"; o.barGapWidthPct = 60; }
    if (c.type === "pie" || c.type === "doughnut") { o.showPercent = true; o.showValue = false; o.dataLabelColor = "FFFFFF"; }
    s.addChart(types[c.type], data, o);
    const tk = Array.isArray(d.takeaway) ? d.takeaway : [d.takeaway];
    s.addShape(p.ShapeType.rect, { x: 6.6, y: CT, w: 0.06, h: CB - CT, fill: { color: C.accent }, line: { color: C.accent }, objectName: "decor:chart-bar" });
    text(s, tk[0], { x: 6.9, y: CT, w: 2.5, h: 1.4, fontFace: HF, fontSize: 20, bold: true, color: C.primary, objectName: "takeaway-title" });
    if (tk.length > 1) text(s, tk.slice(1).join("\n"), { x: 6.9, y: CT + 1.6, w: 2.5, h: 1.8, fontSize: 14, objectName: "body" });
  },
  table(s, d) {
    title(s, d.title);
    const nc = d.columns.length, nr = d.rows.length;
    const size = nr > 6 || nc > 4 ? 13 : 15;
    const lens = d.columns.map((c, j) => Math.max(String(c).length, ...d.rows.map((r) => String(r[j]).length)));
    const tot = lens.reduce((a, b) => a + Math.max(b, 6), 0), full = W - 2 * M;
    const colW = lens.map((l) => (full * Math.max(l, 6)) / tot);
    const isNum = (v) => /^[-−+]?\s*(R\$|US\$|€|\$)?\s*[\d.,]+\s*(%|mi|mil|bi|x|p\.p\.|h|min|meses)?$/i.test(String(v).trim());
    const head = d.columns.map((c, j) => ({ text: String(c), options: { bold: true, color: onColor(C.primary), fill: { color: C.primary }, fontFace: BF, fontSize: size, align: j > 0 && d.rows.every((r) => isNum(r[j])) ? "right" : "left", valign: "middle" } }));
    const rows = d.rows.map((r, i) => r.map((v, j) => ({ text: String(v), options: { fontFace: BF, fontSize: size, color: TXT, fill: { color: i % 2 ? C.surface : "FFFFFF" }, align: isNum(v) && j > 0 ? "right" : "left", valign: "middle", bold: j === 0 } })));
    const rowH = Math.min(0.72, (CB - CT - (d.note ? 0.4 : 0)) / (nr + 1));
    s.addTable([head, ...rows], { x: M, y: CT + 0.1, w: full, colW, rowH, margin: [0, 0.12, 0, 0.12], border: { type: "solid", color: "D9E0EA", pt: 1 }, objectName: "table" });
    if (d.note) text(s, d.note, { x: M, y: 4.7, w: full, h: 0.3, fontSize: 11, color: MUTE, objectName: "caption" });
  },
  timeline(s, d) {
    title(s, d.title);
    const n = d.items.length, full = W - 2 * M, seg = full / n, y0 = d.takeaway ? 2.15 : 2.35;
    s.addShape(p.ShapeType.line, { x: M + seg / 2, y: y0, w: full - seg, h: 0, line: { color: C.secondary, width: 2 }, objectName: "decor:line" });
    d.items.forEach((it, i) => {
      const cx = M + seg * i + seg / 2;
      text(s, it.when, { x: cx - seg / 2 + 0.05, y: y0 - 0.55, w: seg - 0.1, h: 0.35, fontSize: 14, bold: true, color: C.secondary, align: "center", objectName: "kpi-label" });
      s.addShape(p.ShapeType.ellipse, { x: cx - 0.13, y: y0 - 0.13, w: 0.26, h: 0.26, fill: { color: C.accent }, line: { color: C.accent }, objectName: "decor:dot" + i });
      text(s, it.heading, { x: cx - seg / 2 + 0.1, y: y0 + 0.3, w: seg - 0.2, h: 0.7, fontFace: HF, fontSize: 18, bold: true, color: C.primary, align: "center", objectName: "card-title" });
      text(s, it.text, { x: cx - seg / 2 + 0.1, y: y0 + 1.05, w: seg - 0.2, h: 1.3, fontSize: 14, align: "center", objectName: "body" });
    });
    if (d.takeaway) takeaway(s, d.takeaway, 4.3);
  },
  callout(s, d) {
    title(s, d.title);
    s.addShape(p.ShapeType.rect, { x: M, y: CT, w: W - 2 * M, h: 1.15, fill: { color: C.primary }, line: { color: C.primary }, objectName: "decor:claim" });
    text(s, d.claim, { x: M + 0.3, y: CT, w: W - 2 * M - 0.6, h: 1.15, fontFace: HF, fontSize: 22, bold: true, color: onColor(C.primary), valign: "middle", objectName: "claim" });
    text(s, bulletsOf(d.bullets, { paraSpaceAfter: 16 }), { x: M, y: CT + 1.4, w: W - 2 * M, h: CB - CT - 1.4, fontSize: 20, valign: "middle", objectName: "body" });
  },
  agenda(s, d) {
    title(s, d.title);
    const n = d.items.length, rowH = Math.min(0.95, (CB - CT) / n), y0 = CT + (CB - CT - rowH * n) / 2;
    d.items.forEach((it, i) => {
      const y = y0 + i * rowH, on = d.active == null || d.active === i;
      if (i) s.addShape(p.ShapeType.line, { x: M, y, w: W - 2 * M, h: 0, line: { color: "D9E0EA", width: 1 }, objectName: "decor:rule" + i });
      text(s, String(i + 1).padStart(2, "0"), { x: M, y, w: 0.9, h: rowH, fontFace: HF, fontSize: 28, bold: true, color: on ? C.accent : "9AA5B5", valign: "middle", objectName: "kicker" });
      text(s, it.text ? [{ text: it.heading, options: { fontFace: HF, fontSize: 20, bold: true, color: on ? C.primary : MUTE, breakLine: true } }, { text: it.text, options: { fontSize: 14, color: MUTE } }] : it.heading,
        { x: M + 1.0, y, w: W - 2 * M - 1.0, h: rowH, valign: "middle", ...(it.text ? {} : { fontFace: HF, fontSize: 20, bold: true, color: on ? C.primary : MUTE }), objectName: "card-title" });
    });
  },
  big_stat(s, d) {
    title(s, d.title);
    const size = fitSize(d.value, 4.6, [96, 80, 66, 54, 44]);
    text(s, d.value, { x: M, y: CT + 0.1, w: 4.6, h: 1.9, fontFace: HF, fontSize: size, bold: true, color: C.accent, valign: "bottom", wrap: false, objectName: "kpi-value" });
    text(s, d.label, { x: M, y: CT + 2.1, w: 4.6, h: 0.9, fontSize: 18, bold: true, color: C.primary, objectName: "kpi-label" });
    s.addShape(p.ShapeType.rect, { x: 5.55, y: CT, w: 0.06, h: CB - CT, fill: { color: C.secondary }, line: { color: C.secondary }, objectName: "decor:statbar" });
    text(s, d.text, { x: 5.9, y: CT, w: 3.5, h: CB - CT - (d.source ? 0.4 : 0), fontSize: 20, valign: "middle", objectName: "body" });
    if (d.source) text(s, d.source, { x: 5.9, y: CB - 0.3, w: 3.5, h: 0.3, fontSize: 11, color: MUTE, objectName: "caption" });
  },
  process(s, d) {
    title(s, d.title);
    const n = d.items.length, gap = 0.45, w = (W - 2 * M - gap * (n - 1)) / n, bh = 1.0, y0 = d.takeaway ? 1.9 : 2.15;
    d.items.forEach((it, i) => {
      const x = M + i * (w + gap), fill = [C.primary, C.secondary][i % 2];
      s.addShape(p.ShapeType.roundRect, { x, y: y0, w, h: bh, rectRadius: 0.08, fill: { color: fill }, line: { color: fill }, objectName: "decor:step" + i });
      text(s, it.heading, { x: x + 0.1, y: y0, w: w - 0.2, h: bh, fontFace: HF, fontSize: n === 4 ? 16 : 18, bold: true, color: onColor(fill), align: "center", valign: "middle", objectName: "card-title" });
      if (i < n - 1) s.addShape(p.ShapeType.rightArrow, { x: x + w + 0.08, y: y0 + bh / 2 - 0.14, w: gap - 0.16, h: 0.28, fill: { color: C.accent }, line: { color: C.accent }, objectName: "decor:arrow" + i });
      text(s, it.text, { x, y: y0 + bh + 0.25, w, h: 1.3, fontSize: 14, align: "center", objectName: "body" });
    });
    if (d.takeaway) takeaway(s, d.takeaway, 4.3);
  },
  quote(s, d) {
    title(s, d.title);
    text(s, "\u201C", { x: M, y: CT - 0.1, w: 0.8, h: 1.1, fontFace: HF, fontSize: 96, bold: true, color: C.accent, wrap: false, objectName: "kicker" });
    text(s, d.quote, { x: M + 0.9, y: CT + 0.2, w: W - 2 * M - 1.2, h: 2.1, fontFace: HF, fontSize: d.quote.length > 140 ? 22 : 26, color: C.primary, valign: "middle", objectName: "claim" });
    text(s, [{ text: d.author, options: { bold: true, fontSize: 16, color: TXT, breakLine: !!d.role } }].concat(d.role ? [{ text: d.role, options: { fontSize: 14, color: MUTE } }] : []),
      { x: M + 0.9, y: CT + 2.6, w: W - 2 * M - 1.2, h: 0.8, objectName: "caption-author" });
  },
  split(s, d) {
    const img = { fit: "cover", ...d.image };
    placeImage(s, img, { x: 0, y: 0, w: 4.6, h: H });
    const x = 5.1, w = W - x - M;
    text(s, d.title, { x, y: 0.38, w: 3.3, h: 1.8, fontFace: HF, fontSize: 24, bold: true, color: C.primary, objectName: "title" });
    const body = d.bullets ? bulletsOf(d.bullets, { paraSpaceAfter: 12 }) : d.text;
    text(s, body, { x, y: 2.4, w, h: CB - 2.4, fontSize: 16, valign: "top", objectName: "body" });
  },
  closing(s, d) {
    text(s, d.title, { x: M, y: 1.3, w: 8.2, h: 1.9, fontFace: HF, fontSize: 38, bold: true, color: "FFFFFF", valign: "bottom", objectName: "title" });
    if (d.subtitle) text(s, d.subtitle, { x: M, y: 3.6, w: 8, h: 0.5, fontSize: 18, color: "DCE6F2", objectName: "subtitle" });
    if (d.bullets) text(s, bulletsOf(d.bullets, { paraSpaceAfter: 8 }), { x: M, y: d.subtitle ? 4.15 : 3.6, w: 8.2, h: 1.1, fontSize: 16, color: "DCE6F2", objectName: "body" });
    if (d.meta) text(s, d.meta, { x: M, y: 5.0, w: 8, h: 0.3, fontSize: 12, color: "B7C7DA", objectName: "caption" });
  },
};
function takeaway(s, str, y) {
  s.addShape(p.ShapeType.rect, { x: M, y, w: W - 2 * M, h: 0.7, fill: { color: C.surface }, line: { color: C.surface }, objectName: "decor:takeaway" });
  s.addShape(p.ShapeType.rect, { x: M, y, w: 0.07, h: 0.7, fill: { color: C.accent }, line: { color: C.accent }, objectName: "decor:takeaway-bar" });
  text(s, str, { x: M + 0.3, y, w: W - 2 * M - 0.5, h: 0.7, fontSize: 15, bold: true, color: C.primary, valign: "middle", objectName: "takeaway" });
}

// ---------- build ----------
outline.slides.forEach((d, i) => {
  const name = LAYOUTS[d.layout].alias || d.layout;
  const dark = name === "cover" || name === "section" || name === "closing";
  const s = p.addSlide({ masterName: dark ? "DARK" : "CONTENT" });
  L[name](s, d);
  if (!dark) name === "split" ? footer(s, 5.1, 3.3) : footer(s);
  s.addNotes(`layout:${name}${d.notes ? "\n" + d.notes : ""}`);
});
await p.writeFile({ fileName: outPath });
console.log("ok " + outPath + " (" + outline.slides.length + " slides, marca " + (brandName || "ativa/padrão") + ")");
