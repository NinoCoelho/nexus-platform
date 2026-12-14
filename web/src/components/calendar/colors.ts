/**
 * Cor por calendário. Vive no engine (campo `color` do calendário); guardamos o
 * nome do token de tema (nunca um hex), assim a cor acompanha claro/escuro.
 * O localStorage é só legado: valores antigos migram para o engine uma vez
 * (ver `migrateLegacyColors`) e ficam como fallback até isso acontecer.
 */
export const CAL_COLORS: { token: string; label: string }[] = [
  { token: "accent", label: "Verde-azulado" },
  { token: "attention", label: "Laranja" },
  { token: "success", label: "Verde" },
  { token: "warning", label: "Âmbar" },
  { token: "danger", label: "Vermelho" },
  { token: "text-muted", label: "Cinza" },
];

const KEY = "nxp_calendar_colors";

function readAll(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}") as Record<string, string>;
  } catch {
    return {};
  }
}

/** Token escolhido, ou um padrão estável derivado do índice do calendário. */
export function colorToken(path: string, index: number, serverColor?: string | null): string {
  const valid = (t?: string | null) => (t && CAL_COLORS.some((c) => c.token === t) ? t : undefined);
  return valid(serverColor) ?? valid(readAll()[path]) ?? CAL_COLORS[index % CAL_COLORS.length].token;
}

/** Envia ao engine as cores antigas do localStorage para calendários sem cor no servidor. */
export async function migrateLegacyColors(
  calendars: { path: string; color?: string | null }[],
  save: (path: string, token: string) => Promise<unknown>,
): Promise<boolean> {
  const all = readAll();
  let changed = false;
  for (const c of calendars) {
    const old = all[c.path];
    if (c.color || !old || !CAL_COLORS.some((x) => x.token === old)) continue;
    try { await save(c.path, old); forgetColor(c.path); changed = true; } catch { /* tenta na próxima carga */ }
  }
  return changed;
}

export function forgetColor(path: string): void {
  const all = readAll();
  delete all[path];
  localStorage.setItem(KEY, JSON.stringify(all));
}

export const colorVar = (token: string) => `var(--${token})`;
