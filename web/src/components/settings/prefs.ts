// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Preferências de interface do usuário (localStorage) — densidade, tamanho
// de fonte e notificações. Aplicadas ao carregar o módulo, para valerem desde
// o boot (o diálogo é importado pelo App). Tema vive em styles/theme.ts.

export type Density = "compact" | "comfortable" | "spacious";
export type FontSize = "small" | "medium" | "large";

const DENSITY_KEY = "nxp-density";
const FONT_KEY = "nxp-font-size";
const NOTIF_KEY = "nxp-notif-prefs";

const DENSITY_SCALE: Record<Density, number> = { compact: 0.8, comfortable: 1, spacious: 1.2 };
const FONT_SCALE: Record<FontSize, number> = { small: 0.92, medium: 1, large: 1.12 };

// Valores-base de tokens.css; o override inline escala a partir deles.
const SPACE_BASE: Record<string, number> = { "--space-1": 4, "--space-2": 8, "--space-3": 12, "--space-4": 16 };
const TEXT_BASE: Record<string, number> = {
  "--text-xs": 12, "--text-sm": 13, "--text-base": 14.5, "--text-md": 16,
  "--text-reading": 17.5, "--text-lg": 20,
};

export function getDensity(): Density {
  const v = localStorage.getItem(DENSITY_KEY);
  return v === "compact" || v === "spacious" ? v : "comfortable";
}
export function getFontSize(): FontSize {
  const v = localStorage.getItem(FONT_KEY);
  return v === "small" || v === "large" ? v : "medium";
}

function scaleVars(base: Record<string, number>, k: number) {
  const root = document.documentElement.style;
  for (const [name, px] of Object.entries(base)) {
    if (k === 1) root.removeProperty(name);
    else root.setProperty(name, `${Math.round(px * k * 100) / 100}px`);
  }
}

export function applyUiPrefs() {
  scaleVars(SPACE_BASE, DENSITY_SCALE[getDensity()]);
  scaleVars(TEXT_BASE, FONT_SCALE[getFontSize()]);
}
export function setDensity(v: Density) {
  localStorage.setItem(DENSITY_KEY, v);
  applyUiPrefs();
}
export function setFontSize(v: FontSize) {
  localStorage.setItem(FONT_KEY, v);
  applyUiPrefs();
}

export interface NotifPrefs {
  desktop: boolean;
  sound: boolean;
}
export function getNotifPrefs(): NotifPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(NOTIF_KEY) ?? "{}");
    return { desktop: raw.desktop !== false, sound: raw.sound === true };
  } catch {
    return { desktop: true, sound: false };
  }
}
export function setNotifPrefs(p: NotifPrefs) {
  localStorage.setItem(NOTIF_KEY, JSON.stringify(p));
}

applyUiPrefs();
