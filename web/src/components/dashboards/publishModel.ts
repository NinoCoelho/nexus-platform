// Lógica pura do "Publicar em dashboard" (widget de app -> dashboard).

/** Título sugerido para um dashboard novo: título do widget, senão o nome da pasta do app. */
export function suggestDashboardTitle(widgetTitle: string | null | undefined, folder: string): string {
  const w = (widgetTitle ?? "").trim();
  const base = w || folder.split("/").filter(Boolean).pop() || "";
  return base.slice(0, 80);
}
