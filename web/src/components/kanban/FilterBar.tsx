// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Button } from "../Button";
import { useT } from "../../i18n";
import { PRIORITIES, priorityLabel } from "./CardDialog";
import type { Card } from "./api";

export interface Filters { text: string; label: string; assignee: string; priority: string }
export const NO_FILTERS: Filters = { text: "", label: "", assignee: "", priority: "" };

export const isFiltering = (f: Filters) => !!(f.text || f.label || f.assignee || f.priority);

const has = (list: string[] | undefined, needle: string) =>
  (list ?? []).some((x) => x.toLowerCase().includes(needle.toLowerCase()));

export function matches(c: Card, f: Filters): boolean {
  if (f.text && !`${c.title}\n${c.body ?? ""}`.toLowerCase().includes(f.text.toLowerCase())) return false;
  if (f.label && !has(c.labels, f.label.replace(/^#/, ""))) return false;
  if (f.assignee && !has(c.assignees, f.assignee.replace(/^@/, ""))) return false;
  if (f.priority && c.priority !== f.priority) return false;
  return true;
}

export function FilterBar({ filters, onChange }: { filters: Filters; onChange: (f: Filters) => void }) {
  const { t } = useT();
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => onChange({ ...filters, [k]: e.target.value });
  return (
    <div className="kbx-filters" role="search">
      <input className="input" type="search" aria-label={t("kanban.filter.searchAria")} placeholder={t("kanban.filter.search")} value={filters.text} onChange={set("text")} />
      <input className="input" aria-label={t("kanban.filter.labelAria")} placeholder={t("kanban.filter.label")} value={filters.label} onChange={set("label")} />
      <input className="input" aria-label={t("kanban.filter.assigneeAria")} placeholder={t("kanban.filter.assignee")} value={filters.assignee} onChange={set("assignee")} />
      <select className="input" aria-label={t("kanban.filter.priorityAria")} value={filters.priority} onChange={set("priority")}>
        <option value="">{t("kanban.filter.anyPriority")}</option>
        {[...PRIORITIES].reverse().map((p) => <option key={p} value={p}>{priorityLabel(p)}</option>)}
      </select>
      {isFiltering(filters) && <Button size="compact" variant="ghost" onClick={() => onChange(NO_FILTERS)}>{t("kanban.filter.clear")}</Button>}
    </div>
  );
}
