// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { call } from "../mind/http";

export interface KEntity { id: number; name: string; type: string; degree: number }
export interface KEdge { source: number; target: number; relation: string; strength: number }
export interface KSubgraph { enabled?: boolean; nodes: KEntity[]; edges: KEdge[] }
export interface KStats { enabled: boolean; entities: number; triples: number; types: Record<string, number> }
export interface KHealth { ready?: boolean; error?: string | null; [k: string]: unknown }
export interface KRelation {
  entity_id: number; entity_name: string; entity_type: string;
  relation: string; direction: "outgoing" | "incoming"; strength: number;
}
export interface KDetail {
  enabled: boolean;
  entity: { id: number; name: string; type: string; description?: string } | null;
  type_path?: string[];
  degree: number;
  relations: KRelation[];
  chunks: { chunk_id: string; source_path: string; heading: string }[];
}
export interface KHit { chunk_id: string; source_path: string; heading: string; content: string; score: number; source: string }
export interface KQuery { enabled?: boolean; results: KHit[]; subgraph: { nodes: KEntity[]; edges: KEdge[] } }

export interface AgentNode { id: string; label: string; type: "agent" | "skill" | "session"; meta: Record<string, unknown> }
export interface AgentEdge { source: string; target: string; label: string }

export interface TaxNode { type: string; description: string; count: number; total: number; children: TaxNode[] }
export interface TaxSuggestion { type: string; label: string; count: number; parent: string; score: number; reason: string }

const q = encodeURIComponent;
export const graphApi = {
  stats: () => call<KStats>("GET", "/graph/knowledge/stats"),
  health: () => call<KHealth>("GET", "/graph/knowledge/health"),
  entities: (search: string, type: string | null, limit = 100) =>
    call<{ enabled: boolean; entities: KEntity[]; total: number }>(
      "GET", `/graph/knowledge/entities?limit=${limit}${search ? `&search=${q(search)}` : ""}${type ? `&type=${q(type)}` : ""}`),
  detail: (id: number) => call<KDetail>("GET", `/graph/knowledge/entity/${id}`),
  subgraph: (seed: number, hops = 2) => call<KSubgraph>("GET", `/graph/knowledge/subgraph?seed=${seed}&hops=${hops}&width=25`),
  query: (query: string) => call<KQuery>("POST", "/graph/knowledge/query", { query, limit: 10 }),
  taxonomy: () => call<{ enabled: boolean; seeded: boolean; tree: TaxNode[]; orphans: number }>("GET", "/graph/knowledge/taxonomy"),
  suggest: () => call<{ suggestions: TaxSuggestion[] }>("POST", "/graph/knowledge/taxonomy/suggest", {}),
  applyTaxonomy: (items: { type: string; parent: string }[]) =>
    call<{ applied: string[]; errors: { type: string; error: string }[] }>("POST", "/graph/knowledge/taxonomy/apply", { items }),
  agents: () => call<{ nodes: AgentNode[]; edges: AgentEdge[] }>("GET", "/graph"),
};
