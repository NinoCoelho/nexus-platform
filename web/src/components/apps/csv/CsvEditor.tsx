// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ChartColumn, ChevronDown, ChevronUp, X } from "lucide-react";
import ProposeWidgetsDialog from "../widgets/ProposeWidgetsDialog";
import { Button } from "../../Button";
import { useT, errorMessage, fmtNumber } from "../../../i18n";
import { useVaultEvents } from "../../../hooks/useVaultEvents";
import {
  addVaultCsvRow,
  deleteVaultCsvRow,
  getVaultCsv,
  setVaultCsvSchema,
  updateVaultCsvCell,
  type CsvPage,
} from "./api";
import "./csv.css";
import { useConfirm } from "../../../hooks/useConfirm";

const PAGE_SIZE = 50;

const msg = errorMessage;

export default function CsvEditor({ path }: { path: string }) {
  const { t } = useT();
  const [page, setPage] = useState<CsvPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [schemaOpen, setSchemaOpen] = useState(false);
  const [vizOpen, setVizOpen] = useState(false);

  // Only the latest response counts: rapid clicks on sort/paginate do not
  // let an old response overwrite the new one.
  const reqId = useRef(0);
  const load = useCallback(async () => {
    const id = ++reqId.current;
    setError(null);
    try {
      const next = await getVaultCsv(path, { offset, limit: PAGE_SIZE, sort: sort ?? undefined, sort_dir: sortDir });
      if (id !== reqId.current) return;
      // Deleted the last row of the last page: go back one page.
      if (next.rows.length === 0 && offset > 0) { setOffset(Math.max(0, offset - PAGE_SIZE)); return; }
      setPage(next);
    } catch (e) {
      if (id === reqId.current) setError(msg(e));
    }
  }, [path, offset, sort, sortDir]);

  useEffect(() => { void load(); }, [load]);

  // Another writer (agent, other tab) changed the file: reload. Ignored
  // while a local mutation is in flight — it already reloads when done.
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useVaultEvents((ev) => {
    if (ev.path !== path || ev.type !== "vault.indexed" || busy) return;
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = null; void load(); }, 200);
  });
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const onSort = (col: string) => {
    if (sort === col) setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    else { setSort(col); setSortDir("asc"); }
    setOffset(0);
  };

  const mutate = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try { await fn(); await load(); } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  };

  const [confirm, confirmEl] = useConfirm();
  const removeRow = async (index: number) => {
    if (!(await confirm({ title: t("apps.csv.deleteRow"), message: t("apps.csv.deleteRowConfirm", { n: index + 1 }), confirmLabel: t("apps.csv.deleteRow") }))) return;
    await mutate(() => deleteVaultCsvRow(path, index));
  };

  const totalPages = useMemo(() => (page ? Math.max(1, Math.ceil(page.total_rows / PAGE_SIZE)) : 1), [page]);
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  if (error && !page) return <div className="ax-csv-error" role="alert">{error}</div>;
  if (!page) return <div className="ax-csv-loading">{t("common.loading")}</div>;

  return (
    <div className="ax-csv">
      {confirmEl}
      <ProposeWidgetsDialog path={path} open={vizOpen} onClose={() => setVizOpen(false)} />
      <div className="ax-csv-toolbar">
        <span className="ax-csv-meta">
          {t("apps.csv.meta", { rows: fmtNumber(page.total_rows), cols: page.columns.length })}
        </span>
        <div className="ax-csv-spacer" />
        <Button size="compact" disabled={busy} onClick={() => void mutate(() => {
          const blank: Record<string, string> = {};
          for (const c of page.columns) blank[c] = "";
          return addVaultCsvRow(path, blank);
        })}>{t("apps.csv.addRow")}</Button>
        <Button size="compact" onClick={() => setVizOpen(true)} title={t("vault.chart.proposeWidgets")}>
          <ChartColumn size={14} aria-hidden /> {t("vault.chart.proposeWidgets")}
        </Button>
        <Button size="compact" onClick={() => setSchemaOpen((s) => !s)}>{t("apps.csv.schema")}</Button>
      </div>
      {error && <div className="ax-csv-error" role="alert">{error}</div>}
      {schemaOpen && (
        <SchemaPanel
          path={path}
          columns={page.columns}
          onClose={() => setSchemaOpen(false)}
          onSaved={() => { setSchemaOpen(false); void load(); }}
        />
      )}
      <div className="ax-csv-wrap">
        <table className="ax-csv-table">
          <thead>
            <tr>
              {page.columns.map((c) => (
                <th key={c} onClick={() => onSort(c)} className="ax-csv-th">
                  {c}
                  {sort === c && <span className="ax-csv-sort">{sortDir === "asc" ? " ▲" : " ▼"}</span>}
                </th>
              ))}
              <th className="ax-csv-th ax-csv-th-act" />
            </tr>
          </thead>
          <tbody>
            {page.rows.map((row, i) => (
              <tr key={offset + i}>
                {page.columns.map((c) => (
                  <td key={c} className="ax-csv-td">
                    <input
                      className="ax-csv-cell"
                      aria-label={t("apps.csv.cellAria", { col: c, n: offset + i + 1 })}
                      defaultValue={String(row[c] ?? "")}
                      disabled={busy}
                      onBlur={(e) => {
                        const next = e.target.value;
                        if (next !== String(row[c] ?? "")) void mutate(() => updateVaultCsvCell(path, offset + i, c, next));
                      }}
                    />
                  </td>
                ))}
                <td className="ax-csv-td ax-csv-td-act">
                  <button
                    className="ax-csv-icon"
                    title={t("apps.csv.deleteRow")}
                    aria-label={t("apps.csv.deleteRow")}
                    disabled={busy}
                    onClick={() => void removeRow(offset + i)}
                  >
                    <X size={14} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="ax-csv-pager">
        <Button size="compact" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>{t("apps.csv.prev")}</Button>
        <span className="ax-csv-meta">{currentPage} / {totalPages}</span>
        <Button size="compact" disabled={offset + PAGE_SIZE >= page.total_rows} onClick={() => setOffset(offset + PAGE_SIZE)}>{t("apps.csv.next")}</Button>
      </div>
    </div>
  );
}

function SchemaPanel({ path, columns, onClose, onSaved }: {
  path: string;
  columns: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useT();
  const [draft, setDraft] = useState<{ name: string; rename_from?: string }[]>(
    () => columns.map((c) => ({ name: c, rename_from: c })),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setBusy(true);
    setError(null);
    try { await setVaultCsvSchema(path, draft); onSaved(); } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  };

  const [confirm, confirmEl] = useConfirm();
  const removeColumn = async (i: number) => {
    const col = draft[i];
    // a column added in this draft has no data yet: nothing to lose
    if (col.rename_from && !(await confirm({ title: t("apps.csv.colRemove"), message: t("apps.csv.colRemoveConfirm", { name: col.rename_from }), confirmLabel: t("apps.csv.colRemove") }))) return;
    setDraft((d) => d.filter((x) => x !== col));
  };

  const move = (i: number, delta: number) => {
    const j = i + delta;
    if (j < 0 || j >= draft.length) return;
    const next = draft.slice();
    [next[i], next[j]] = [next[j], next[i]];
    setDraft(next);
  };

  return (
    <div className="ax-csv-schema">
      {confirmEl}
      <div className="ax-csv-schema-head">
        <strong>{t("apps.csv.editSchema")}</strong>
        <Button size="compact" variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
      </div>
      {error && <div className="ax-csv-error" role="alert">{error}</div>}
      <ul className="ax-csv-schema-list">
        {draft.map((c, i) => (
          <li key={i} className="ax-csv-schema-row">
            <input
              className="ax-csv-cell ax-csv-cell-boxed"
              aria-label={t("apps.csv.colName", { n: i + 1 })}
              value={c.name}
              onChange={(e) => setDraft((d) => d.map((x, k) => (k === i ? { ...x, name: e.target.value } : x)))}
            />
            <span className="ax-csv-from">
              {c.rename_from ? <><ArrowLeft size={12} /> {c.rename_from}</> : t("apps.csv.newCol")}
            </span>
            <button className="ax-csv-icon" aria-label={t("apps.csv.colUp")} onClick={() => move(i, -1)} disabled={i === 0}><ChevronUp size={14} /></button>
            <button className="ax-csv-icon" aria-label={t("apps.csv.colDown")} onClick={() => move(i, 1)} disabled={i === draft.length - 1}><ChevronDown size={14} /></button>
            <button className="ax-csv-icon" title={t("apps.csv.colRemove")} aria-label={t("apps.csv.colRemove")} onClick={() => void removeColumn(i)}><X size={14} /></button>
          </li>
        ))}
      </ul>
      <div className="ax-csv-schema-actions">
        <Button size="compact" onClick={() => setDraft((d) => [...d, { name: t("apps.csv.newColName", { n: d.length + 1 }) }])}>{t("apps.csv.addCol")}</Button>
        <Button size="compact" variant="primary" disabled={busy} onClick={() => void save()}>{t("apps.csv.saveSchema")}</Button>
      </div>
    </div>
  );
}
