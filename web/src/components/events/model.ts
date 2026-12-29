// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure rules of the event queue screen (node:test).

export type State = "pending" | "running" | "waiting" | "ok" | "failed" | "blocked" | "discarded";
export const STATES: State[] = ["failed", "blocked", "pending", "running", "waiting", "ok", "discarded"];

export interface Item {
  id: string;
  source: string;
  event: string;
  workflow_id: string;
  state: State;
  attempts: number;
  next_at: number;
  block_key: string | null;
  error_code: string | null;
  created_at: number;
  updated_at: number;
  title?: string;
  error?: string | null;
  email?: string;
  details?: Record<string, unknown>;
}

export interface Queue {
  items: Item[];
  states: Partial<Record<State, number>>;
  blocks: { block_key: string; count: number }[];
}

export const canRetry = (s: State): boolean => s === "failed" || s === "blocked" || s === "discarded";
export const canDiscard = (s: State): boolean => s === "failed" || s === "blocked" || s === "pending";
export const canRunAgain = (s: State): boolean => canRetry(s) || s === "ok";

/** "auth:m365" -> {kind: "auth", target: "m365"}. */
export function parseBlock(key: string): { kind: string; target: string } {
  const at = key.indexOf(":");
  return at < 0 ? { kind: key, target: "" } : { kind: key.slice(0, at), target: key.slice(at + 1) };
}

export const tone = (s: State): "success" | "warning" | "danger" | undefined =>
  s === "ok" ? "success" : s === "failed" ? "danger" : s === "blocked" || s === "waiting" ? "warning" : undefined;

/** Selected ids that still exist and accept the action. */
export const selectable = (items: Item[], picked: Set<string>, can: (s: State) => boolean): string[] =>
  items.filter((i) => picked.has(i.id) && can(i.state)).map((i) => i.id);
