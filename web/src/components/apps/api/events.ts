// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Canal de eventos do vault (SSE `/vault/events`), compartilhado por todos os
 * componentes, como no nexus original: uma conexão para N assinantes, aberta
 * no primeiro e fechada no último. Eventos: `vault.indexed`, `vault.removed`,
 * `graphrag.*`.
 */
import { subscribeSse } from "../http";

export type VaultEventType =
  | "vault.indexed"
  | "vault.removed"
  | "graphrag.indexed"
  | "graphrag.removed"
  | "graphrag.conflicts"
  | "graphrag.conflict_resolved"
  | "graphrag.entities_merged";

export interface VaultEvent {
  type: VaultEventType;
  path?: string;
  count?: number;
}

export type VaultEventListener = (event: VaultEvent) => void;

const listeners = new Set<VaultEventListener>();
let stop: (() => void) | null = null;

export function subscribeVaultEvents(listener: VaultEventListener): () => void {
  listeners.add(listener);
  if (!stop) {
    stop = subscribeSse("/api/vault/events", (kind, data) => {
      const type = ((data.type as string | undefined) ?? kind) as VaultEventType;
      if (!type) return;
      const ev: VaultEvent = { type, path: data.path as string | undefined, count: data.count as number | undefined };
      for (const fn of listeners) fn(ev);
    });
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && stop) {
      stop();
      stop = null;
    }
  };
}
