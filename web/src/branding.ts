// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Marca corporativa (global_settings `branding`, vem em /api/config → host.branding):
// converts to `--brand-*` CSS vars, with fallback to the current theme.

export interface Branding {
  name?: string;
  logo?: string | null;
  colors?: Partial<Record<"primary" | "accent" | "background" | "surface" | "text", string>>;
  font?: { family?: string; url?: string | null };
  updated_at?: string;
}

/** Default shown in admin ("restore default"): mirrors the theme (tokens.css). */
export const DEFAULT_BRANDING = {
  name: "",
  logo: null,
  colors: { primary: "#0f5c57", accent: "#c27a2c", background: "#f5f2ec", surface: "#fbf9f5", text: "#1f1c17" },
  font: { family: "", url: null },
} satisfies Branding;

const HEX = /^#[0-9a-fA-F]{6}$/;
const FAMILY = /^[\w .,'"-]{1,100}$/;

// Fallback = current theme variable, so a screen without branding looks identical to today.
const THEME_FALLBACK = {
  primary: "var(--accent)",
  accent: "var(--accent-hover)",
  background: "var(--bg)",
  surface: "var(--surface)",
  text: "var(--text)",
} as const;

export function brandingToCssVars(branding?: Branding | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const key of Object.keys(THEME_FALLBACK) as (keyof typeof THEME_FALLBACK)[]) {
    const v = branding?.colors?.[key];
    out[`--brand-${key}`] = typeof v === "string" && HEX.test(v) ? v : THEME_FALLBACK[key];
  }
  const fam = branding?.font?.family;
  out["--brand-font"] = typeof fam === "string" && FAMILY.test(fam) && fam.trim()
    ? `${fam.includes(",") ? fam : `"${fam.replace(/"/g, "")}"`}, var(--font-ui)`
    : "var(--font-ui)";
  return out;
}
