// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Colors by token only (light/dark): the type becomes a stable palette index. */
const PALETTE = ["var(--accent)", "var(--attention)", "var(--warning)", "var(--success)", "var(--danger)", "var(--text-muted)", "var(--info)"];

export function typeColor(t: string): string {
  let h = 0;
  for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

/** type → raiz do seu ramo na taxonomia (tipos de um mesmo ramo compartilham a cor). */
export function rootMap(tree: { type: string; children: unknown[] }[]): Map<string, string> {
  const out = new Map<string, string>();
  const walk = (n: { type: string; children: unknown[] }, root: string) => {
    out.set(n.type, root);
    for (const c of n.children as { type: string; children: unknown[] }[]) walk(c, root);
  };
  for (const r of tree) walk(r, r.type);
  return out;
}
