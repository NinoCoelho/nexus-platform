#!/usr/bin/env node
// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Gera o ícone da marca ("n" itálico + ponto vermelho) em todos os tamanhos usados
// pelo web, admin, extensão Chrome, satélite (Tauri) e app iOS. Fonte única: este arquivo.
// Uso: node scripts/gen-brand-icons.mjs [--preview <dir>]   (sem flag: grava no repo)
//      Requer: web/node_modules (playwright-core + chromium) e, p/ o .icns, macOS (iconutil).
import { chromium } from "../web/node_modules/playwright-core/index.mjs";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const FONT = fs.readFileSync(path.join(ROOT, "brand/fonts/newsreader-italic.woff2")).toString("base64");
const INK = "#0f5c57", PAPER = "#f5f2ec", RED = "#d92d20";

// Ícone: quadrado arredondado (22%) teal, "n" itálico papel, ponto vermelho na linha de base.
// px = lado final; radius=0 gera quadrado cheio (p/ superfícies que o SO mascara).
const html = (px, radius = 0.22) => {
const dot = px <= 48 ? 0.18 : 0.135; // ponto maior nos tamanhos pequenos p/ não sumir
return `<style>
@font-face{font-family:N;src:url(data:font/woff2;base64,${FONT});font-style:italic;font-weight:200 800}
*{margin:0;padding:0;box-sizing:border-box}html,body{background:transparent}
.i{width:${px}px;height:${px}px;border-radius:${px * radius}px;background:${INK};position:relative;overflow:hidden}
.n{position:absolute;left:0;right:0;top:${px * 0.5}px;transform:translate(${-px * 0.105}px,-50%);text-align:center;
   font-family:N;font-style:italic;font-weight:500;font-size:${px * 0.78}px;line-height:1;color:${PAPER};
   letter-spacing:-.04em;white-space:nowrap}
.d{position:absolute;border-radius:50%;background:${RED};
   width:${px * dot}px;height:${px * dot}px;left:${px * (0.655 + (0.135 - dot) / 2)}px;top:${px * (0.547 + (0.135 - dot))}px}
</style><div class="i"><div class="n">n</div><div class="d"></div></div>`;
};

const args = process.argv.slice(2);
const preview = args[0] === "--preview" ? path.resolve(args[1]) : null;
const dest = (rel) => (preview ? path.join(preview, path.basename(rel)) : path.join(ROOT, rel));

const browser = await chromium.launch();
async function render(px, file, { radius = 0.22, opaque = false } = {}) {
  const page = await browser.newPage({ viewport: { width: px, height: px }, deviceScaleFactor: 1 });
  await page.setContent(html(px, radius));
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(150);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  await page.screenshot({ path: file, omitBackground: !opaque, clip: { x: 0, y: 0, width: px, height: px } });
  await page.close();
}

const jobs = [
  // web + admin (favicon, apple-touch, PWA)
  ...["web", "admin"].flatMap((app) => [
    [32, `${app}/public/favicon-32.png`], [180, `${app}/public/apple-touch-icon.png`, { radius: 0 }],
    [192, `${app}/public/icon-192.png`], [512, `${app}/public/icon-512.png`],
  ]),
  // extensão Chrome
  [16, "chrome/icons/icon16.png"], [48, "chrome/icons/icon48.png"], [128, "chrome/icons/icon128.png"],
  // satélite (Tauri) — a bandeja continua monocromática (template do SO), não muda
  [32, "satellite/src-tauri/icons/32x32.png"], [128, "satellite/src-tauri/icons/128x128.png"],
  [256, "satellite/src-tauri/icons/128x128@2x.png"], [512, "satellite/src-tauri/icons/icon.png"],
  // iOS: 1024 quadrado cheio e opaco (sem alpha) — o iOS aplica a máscara de cantos
  [1024, "ios/Nexus/Assets.xcassets/AppIcon.appiconset/AppIcon.png", { radius: 0, opaque: true }],
];
for (const [px, rel, o] of jobs) { await render(px, dest(rel), o); console.log("ok", rel); }

if (!preview && process.platform === "darwin") {
  const set = fs.mkdtempSync(path.join(ROOT, "brand/.icon-")) + ".iconset";
  fs.mkdirSync(set);
  for (const n of [16, 32, 128, 256, 512]) {
    await render(n, path.join(set, `icon_${n}x${n}.png`));
    await render(n * 2, path.join(set, `icon_${n}x${n}@2x.png`));
  }
  execFileSync("iconutil", ["-c", "icns", set, "-o", path.join(ROOT, "satellite/src-tauri/icons/icon.icns")]);
  fs.rmSync(set, { recursive: true }); fs.rmSync(set.replace(/\.iconset$/, ""), { recursive: true });
  console.log("ok satellite icon.icns");
}
if (preview) await render(1024, path.join(preview, "master-1024.png"));
await browser.close();
