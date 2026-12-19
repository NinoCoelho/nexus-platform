// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Limite WIP e cor da coluna vivem no engine (lane.wip_limit / lane.color).
// Migração única: valores antigos do localStorage (`kanban:lanemeta:<board>`) são
// enviados ao engine quando a coluna ainda não tem valor no servidor.
import { useEffect, useMemo } from "react";
import { t } from "../../i18n";
import { kanban, type Lane } from "./api";

export interface LaneMeta { wip?: number; color?: string }
export const LANE_COLORS = ["", "accent", "success", "warning", "danger", "info"] as const;
const COLOR_KEY = {
  "": "kanban.color.none", accent: "kanban.color.accent", success: "kanban.color.success",
  warning: "kanban.color.warning", danger: "kanban.color.danger", info: "kanban.color.info",
} as const;
export const colorLabel = (c: (typeof LANE_COLORS)[number]): string => t(COLOR_KEY[c]);

const key = (path: string) => `kanban:lanemeta:${path}`;
const readLegacy = (path: string): Record<string, LaneMeta> => {
  try { return JSON.parse(localStorage.getItem(key(path)) ?? "{}") as Record<string, LaneMeta>; } catch { return {}; }
};

export function useLaneMeta(path: string, lanes: Lane[] | undefined, reload: () => void | Promise<void>) {
  const meta = useMemo(() => {
    const out: Record<string, LaneMeta> = {};
    for (const l of lanes ?? []) out[l.id] = { wip: l.wip_limit || undefined, color: l.color || undefined };
    return out;
  }, [lanes]);

  const loaded = !!lanes;
  useEffect(() => {
    if (!loaded) return;
    const legacy = readLegacy(path);
    if (!Object.keys(legacy).length) return;
    void (async () => {
      let ok = true;
      for (const l of lanes!) {
        const old = legacy[l.id];
        if (!old || (l.wip_limit && l.color)) continue;
        const patch: { wip_limit?: number; color?: string } = {};
        if (!l.wip_limit && old.wip) patch.wip_limit = old.wip;
        if (!l.color && old.color) patch.color = old.color;
        if (!Object.keys(patch).length) continue;
        try { await kanban.patchLane(path, l.id, patch); } catch { ok = false; }
      }
      if (ok) {
        try { localStorage.removeItem(key(path)); } catch { /* ignora */ }
        await reload();
      }
    })();
    // só na primeira carga do board
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, loaded]);

  return { meta };
}
