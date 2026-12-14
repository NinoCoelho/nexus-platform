/**
 * Cor por calendário. O engine não guarda cor no arquivo, então a escolha fica
 * no navegador (localStorage), indexada pelo path. Guardamos o nome do token de
 * tema (nunca um hex), assim a cor acompanha claro/escuro.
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
export function colorToken(path: string, index: number): string {
  const saved = readAll()[path];
  if (saved && CAL_COLORS.some((c) => c.token === saved)) return saved;
  return CAL_COLORS[index % CAL_COLORS.length].token;
}

export function saveColor(path: string, token: string): void {
  localStorage.setItem(KEY, JSON.stringify({ ...readAll(), [path]: token }));
}

export function forgetColor(path: string): void {
  const all = readAll();
  delete all[path];
  localStorage.setItem(KEY, JSON.stringify(all));
}

export const colorVar = (token: string) => `var(--${token})`;
