// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { call } from "../mind/http";

export interface BrainNote {
  key: string;
  kind: "memory" | "insight";
  title: string;
  preview: string;
  tags: string[];
  pinned: boolean;
  confidence: string | null;
  source_path: string;
  ts: string;
}
export interface BrainOverview {
  memories: number;
  insights: number;
  pinned: number;
  new_this_week: number;
  last_updated: string | null;
  graph: { enabled: boolean; entities: number; relations: number; top: { id: number; name: string; type: string }[] };
}

export const brainApi = {
  overview: () => call<BrainOverview>("GET", "/brain/overview"),
  feed: (limit = 60, kind?: "memory" | "insight") =>
    call<{ items: BrainNote[]; total: number }>("GET", `/brain/feed?limit=${limit}${kind ? `&kind=${kind}` : ""}`),
  pin: (key: string, pinned: boolean) => call<{ ok: boolean }>("POST", `/brain/memory/pin?pinned=${pinned}`, { key }),
  forget: (key: string) => call<{ ok: boolean }>("POST", "/brain/memory/forget", { key }),
};
