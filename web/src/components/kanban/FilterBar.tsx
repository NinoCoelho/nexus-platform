import { Button } from "../Button";
import { PRIORITY_LABEL } from "./CardDialog";
import type { Card, Priority } from "./api";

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
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => onChange({ ...filters, [k]: e.target.value });
  return (
    <div className="kbx-filters" role="search">
      <input className="input" type="search" aria-label="Buscar cards" placeholder="Buscar…" value={filters.text} onChange={set("text")} />
      <input className="input" aria-label="Filtrar por etiqueta" placeholder="Etiqueta" value={filters.label} onChange={set("label")} />
      <input className="input" aria-label="Filtrar por responsável" placeholder="Responsável" value={filters.assignee} onChange={set("assignee")} />
      <select className="input" aria-label="Filtrar por prioridade" value={filters.priority} onChange={set("priority")}>
        <option value="">Qualquer prioridade</option>
        {(Object.keys(PRIORITY_LABEL) as Priority[]).reverse().map((p) => <option key={p} value={p}>{PRIORITY_LABEL[p]}</option>)}
      </select>
      {isFiltering(filters) && <Button size="compact" variant="ghost" onClick={() => onChange(NO_FILTERS)}>Limpar</Button>}
    </div>
  );
}
