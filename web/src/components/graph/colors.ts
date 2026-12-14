/** Cores só por token (claro/escuro): o tipo vira índice estável na paleta. */
const PALETTE = ["var(--accent)", "var(--attention)", "var(--warning)", "var(--success)", "var(--danger)", "var(--text-muted)", "var(--info)"];

export function typeColor(t: string): string {
  let h = 0;
  for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length];
}
