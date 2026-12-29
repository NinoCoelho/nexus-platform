// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Turns the card's automatic history entries into sentences (pure; `t` is injected).
import type { I18nKey } from "../../i18n";
import type { Card, CardComment } from "./api";

type T = (key: I18nKey, vars?: Record<string, string | number>) => string;
type Label = (assignee: string) => string;

/** Comments people (or a bot) wrote, without the automatic history. */
export const writtenComments = (card: Pick<Card, "comments">): CardComment[] => (card.comments ?? []).filter((c) => !c.event);

const PRIORITIES = ["low", "med", "high", "urgent"];
const ERRORS = ["iteration_limit", "exception", "incomplete", "cancelled"];
const NONE = "—";

export function eventAuthor(c: CardComment, t: T, label: Label): string {
  if (c.author === "agent") return c.event?.by ? t("kanban.history.agentFor", { who: label(c.event.by) }) : t("kanban.history.agent");
  if (c.author === "system") return t("kanban.history.system");
  if (c.author === "webhook") return t("kanban.history.webhook");
  return label(c.author);
}

/** Unknown kinds (a newer server) fall back to the sentence stored with the entry. */
export function eventText(c: CardComment, t: T, label: Label): string {
  const e = c.event;
  if (!e) return c.text;
  const from = e.from || NONE;
  const to = e.to || NONE;
  const prio = (p: string) => (PRIORITIES.includes(p) ? t(`kanban.priority.${p}` as I18nKey) : p);
  switch (e.type) {
    case "created": return t("kanban.history.created", { to });
    case "moved":
      return t(e.completed ? "kanban.history.movedCompleted" : e.reopened ? "kanban.history.movedReopened" : "kanban.history.moved", { from, to });
    case "title": return t("kanban.history.title", { from, to });
    case "due": return t("kanban.history.due", { from, to });
    case "priority": return t("kanban.history.priority", { from: prio(from), to: prio(to) });
    case "body": return t("kanban.history.body");
    case "completed": return t("kanban.history.completed");
    case "reopened": return t("kanban.history.reopened");
    case "labels":
    case "assignees": {
      const show = (l: string[]) => (e.type === "assignees" ? l.map(label) : l).join(", ");
      const changes = [e.added?.length ? `+ ${show(e.added)}` : "", e.removed?.length ? `− ${show(e.removed)}` : ""].filter(Boolean).join("; ");
      return t(e.type === "labels" ? "kanban.history.labels" : "kanban.history.assignees", { changes });
    }
    case "status": {
      if (e.to === "running") return t("kanban.history.runStarted");
      if (e.to === "done") return t("kanban.history.runDone");
      if (e.to !== "failed") return c.text;
      const out = [t("kanban.history.runFailed")];
      if (e.error) out.push(ERRORS.includes(e.error) ? t(`kanban.error.${e.error}` as I18nKey) : e.error);
      if (e.retries) out.push(t("kanban.history.retries", { count: e.retries }));
      return out.join(" ");
    }
    default: return c.text;
  }
}
