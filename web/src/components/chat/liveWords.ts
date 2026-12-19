// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Chat live words: what the agent is "doing", in a light tone.
 *
 * Nothing here shows model, provider or cost — only how the request was read
 * (`routing_hint`) and varying words so the user senses work is
 * happening. The texts live in `i18n/<language>/chat.json` (per-tool lists);
 * only the rule of which list applies to which tool stays here. */
import { t, tList, type I18nKey } from "../../i18n";

export type RoutingHint = { tier?: string | null; domain?: string | null };

/** Matches by a fragment of the tool name (lowercase); the first rule wins. */
const TOOL_LISTS: [RegExp, string][] = [
  [/terminal|shell|bash/, "terminal"],
  [/http|fetch|web|api/, "http"],
  [/vault_(write|edit|append|move)|write|save/, "vault_write"],
  [/vault|file|read|zip/, "vault"],
  [/history_recall|recall/, "recall"],
  [/memory/, "memory"],
  [/kanban|card/, "kanban"],
  [/calendar|heartbeat|schedule/, "calendar"],
  [/datatable|csv|data_table|sql/, "data"],
  [/visual|dashboard|widget|chart|show_/, "visual"],
  [/skill/, "skill"],
  [/page|browser|chrome/, "page"],
  [/ocr|image|vision/, "ocr"],
  [/ask_user/, "ask"],
  [/delegate|subagent|dispatch/, "delegate"],
];

export function toolWords(name: string): string[] {
  const n = name.toLowerCase();
  for (const [re, id] of TOOL_LISTS) if (re.test(n)) return tList(`chat.live.tool.${id}` as I18nKey, { name });
  return tList("chat.live.tool.default", { name });
}
export const thinkingWords = () => tList("chat.live.thinking");
export const writingWords = () => tList("chat.live.writing");
export const digestingWords = () => tList("chat.live.digesting");

const DOMAINS = new Set(["coding", "reasoning", "writing", "general"]);
const TIERS = new Set(["simple", "medium", "complex", "advanced"]);

/** How the request was read, in plain language. Empty if there was no hint. */
export function hintText(h: RoutingHint | null | undefined): string {
  if (!h) return "";
  const domain = h.domain && DOMAINS.has(h.domain) ? t(`chat.hint.d.${h.domain}` as I18nKey) : "";
  const tier = h.tier && TIERS.has(h.tier) ? t(`chat.hint.t.${h.tier}` as I18nKey) : "";
  if (domain && tier) return t("chat.hint.full", { domain, tier });
  if (domain) return t("chat.hint.domain", { domain });
  if (tier) return t("chat.hint.tier", { tier });
  return "";
}
