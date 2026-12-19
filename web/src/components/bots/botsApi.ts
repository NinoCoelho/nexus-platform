// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { api } from "../../api";
import { t } from "../../i18n";
import type { BotItem } from "../chat/bots";

/** Rotas do engine: GET/POST /bots, PATCH/DELETE /bots/{id}, /teams, /sessions/{sid}/team. */

export type TeamMode = "lead" | "round";
export type TeamMember = { id: string; handle: string; name: string };
export type TeamSummary = {
  session_id: string;
  title: string;
  name: string;
  mode: TeamMode;
  members: TeamMember[];
  updated_at: number | string;
};
/** Time como vem em `GET /sessions/{id}` (members = ids de bot). */
export type TeamInfo = { name: string; members: string[]; mode: TeamMode };

export const listTeams = () => api<TeamSummary[]>("GET", "/api/teams");

export const createTeam = (body: TeamInfo) =>
  api<{ session_id: string; team: TeamInfo }>("POST", "/api/teams", body);

export const updateTeam = (sid: string, body: Partial<TeamInfo>) =>
  api<{ team: TeamInfo | null }>("PATCH", `/api/sessions/${encodeURIComponent(sid)}/team`, body);

export const dissolveTeam = (sid: string) =>
  api<{ team: null }>("PATCH", `/api/sessions/${encodeURIComponent(sid)}/team`, { clear: true });

/** Libera mais rodadas na conversa bot→bot depois do limite de cascata. */
export const continueTeam = (sid: string) =>
  api<{ continued: boolean }>("POST", `/api/sessions/${encodeURIComponent(sid)}/team/continue`);

export const deleteBotApi = (id: string, chats: "archive" | "delete" | "keep" = "archive") =>
  api("DELETE", `/api/bots/${encodeURIComponent(id)}?chats=${chats}`);

/** Duplicates: same persona/icon/color/model, name "X (copy)", no history. */
export function duplicateBot(bot: BotItem): Promise<BotItem> {
  return api<BotItem>("POST", "/api/bots", {
    name: t("skills.bots.copyName", { name: bot.name }),
    persona: bot.persona,
    description: bot.description,
    icon: bot.icon,
    color: bot.color,
    model: bot.model ?? "",
  });
}

// ---- manual order (the engine does not store position: per-browser preference) --
const ORDER_KEY = "nxp-bot-order";

export function loadBotOrder(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(ORDER_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export function saveBotOrder(ids: string[]): void {
  try {
    localStorage.setItem(ORDER_KEY, JSON.stringify(ids));
  } catch {
    /* storage blocked — the order only holds for this session */
  }
}

/** Sorts by `order`; bots outside the list keep the original order, at the end. The Master always stays on top. */
export function applyBotOrder<T extends { id: string }>(items: T[], order: string[]): T[] {
  const rank = new Map(order.map((id, i) => [id, i]));
  const head = items.filter((b) => b.id === "main");
  const rest = items.filter((b) => b.id !== "main");
  const sorted = rest
    .map((b, i) => ({ b, i }))
    .sort((x, y) => (rank.get(x.b.id) ?? 1e6 + x.i) - (rank.get(y.b.id) ?? 1e6 + y.i))
    .map((x) => x.b);
  return [...head, ...sorted];
}

/** Moves `id` to the position of `target` and returns the new id order. */
export function moveBefore(ids: string[], id: string, target: string): string[] {
  if (id === target) return ids;
  const without = ids.filter((x) => x !== id);
  const at = without.indexOf(target);
  without.splice(at < 0 ? without.length : at, 0, id);
  return without;
}
