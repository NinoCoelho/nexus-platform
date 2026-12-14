// Limite WIP e cor da coluna: o engine ainda não persiste esses campos, então
// ficam no navegador, por board + coluna.
import { useCallback, useState } from "react";

export interface LaneMeta { wip?: number; color?: string }
export const LANE_COLORS = ["", "accent", "success", "warning", "danger", "info"] as const;
export const COLOR_LABEL: Record<string, string> = {
  "": "nenhuma", accent: "verde-azulado", success: "verde", warning: "âmbar", danger: "vermelho", info: "azul",
};

const key = (path: string) => `kanban:lanemeta:${path}`;
const read = (path: string): Record<string, LaneMeta> => {
  try { return JSON.parse(localStorage.getItem(key(path)) ?? "{}") as Record<string, LaneMeta>; } catch { return {}; }
};

export function useLaneMeta(path: string) {
  const [state, setState] = useState<{ path: string; meta: Record<string, LaneMeta> }>(() => ({ path, meta: read(path) }));
  const meta = state.path === path ? state.meta : read(path);
  const set = useCallback((laneId: string, m: LaneMeta) => {
    const next = { ...read(path), [laneId]: m };
    try { localStorage.setItem(key(path), JSON.stringify(next)); } catch { /* sem storage: vale só nesta sessão */ }
    setState({ path, meta: next });
  }, [path]);
  return { meta, set };
}
