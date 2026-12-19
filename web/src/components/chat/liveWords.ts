// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Palavras vivas do chat: o que o agente "está fazendo", em tom leve.
 *
 * Nada aqui mostra modelo, provedor ou custo — só como o pedido foi lido
 * (`routing_hint`) e palavras que variam para o usuário sentir que há trabalho
 * acontecendo. Os textos vivem em `i18n/<idioma>/chat.json` (listas por ferramenta);
 * aqui só fica a regra de qual lista vale para qual ferramenta. */
import { t, tList, type I18nKey } from "../../i18n";

export type RoutingHint = { tier?: string | null; domain?: string | null };

/** Casa por trecho do nome da ferramenta (minúsculo); a primeira regra vence. */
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

/** Como o pedido foi lido, em linguagem de gente. Vazio se não houve dica. */
export function hintText(h: RoutingHint | null | undefined): string {
  if (!h) return "";
  const domain = h.domain && DOMAINS.has(h.domain) ? t(`chat.hint.d.${h.domain}` as I18nKey) : "";
  const tier = h.tier && TIERS.has(h.tier) ? t(`chat.hint.t.${h.tier}` as I18nKey) : "";
  if (domain && tier) return t("chat.hint.full", { domain, tier });
  if (domain) return t("chat.hint.domain", { domain });
  if (tier) return t("chat.hint.tier", { tier });
  return "";
}
