// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Filtro + ordenação de tabelas do Admin (reutilizável em Users/Groups/Sessions…).
import { useMemo, useState, type ReactNode } from "react";
import { norm } from "./adminSearchIndex";

export function useTableView<T>(rows: T[], text: (r: T) => string, sorters: Record<string, (r: T) => string | number>) {
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(null);
  const view = useMemo(() => {
    const words = norm(q).split(/\s+/).filter(Boolean);
    let out = words.length ? rows.filter((r) => { const h = norm(text(r)); return words.every((w) => h.includes(w)); }) : rows;
    if (sort && sorters[sort.key]) {
      const get = sorters[sort.key];
      out = [...out].sort((a, b) => {
        const x = get(a), y = get(b);
        return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), undefined, { sensitivity: "base" })) * sort.dir;
      });
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, q, sort]);
  const toggle = (key: string) => setSort((s) => (s?.key === key ? (s.dir === 1 ? { key, dir: -1 } : null) : { key, dir: 1 }));
  /** Cabeçalho clicável com indicador de direção. */
  const Th = ({ k, children }: { k: string; children: ReactNode }) => (
    <th aria-sort={sort?.key === k ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      <button type="button" className="admin-th-sort" onClick={() => toggle(k)}>
        {children}{sort?.key === k ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
      </button>
    </th>
  );
  return { q, setQ, view, Th };
}
