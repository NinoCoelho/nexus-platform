// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * DataTableView — interactive CRUD table for a vault data-table file.
 *
 * Features:
 *   - sort/filter/search + pagination
 *   - inline cell edit for simple kinds; modal form for the rest
 *   - schema editor (add/remove/reorder/rename columns)
 *   - CSV import + export
 *   - saved views (filter/sort/hidden-columns presets, persisted in the file)
 *   - vault-link cells render as clickable vault:// links
 *   - formula cells are computed at render time from other fields
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import FormRenderer from "../form/FormRenderer";
import SchemaEditor from "./SchemaEditor";
import { getVaultDataTable, type DataTable } from "../api/datatable";
import DataTableToolbar from "./DataTableToolbar";
import ProposeWidgetsDialog from "../widgets/ProposeWidgetsDialog";
import DataTableGrid from "./DataTableGrid";
import RelatedRowsPanel from "./RelatedRowsPanel";
import RowDetailDrawer from "./RowDetailDrawer";
import { deriveLabelInfo, suggestNextPk, useRefLabels } from "../fields/refOptions";
import { useDataTableActions, type DialogSpec } from "./useDataTableActions";
import { useVaultEvents } from "../../../hooks/useVaultEvents";
import { Button } from "../../Button";
import { ConfirmDialog, Dialog } from "../../ui";
import { useT, errorMessage } from "../../../i18n";
import "./at-table.css";

interface Props {
  path: string;
  /** When set, related-row "Open table" buttons call this with another path. */
  onOpenTable?: (path: string) => void;
  /** When set, renders a "Voltar" button above the table. */
  onBack?: () => void;
}

type RowRecord = Record<string, unknown>;
const PAGE_SIZE = 25;

export default function DataTableView({ path, onOpenTable, onBack }: Props) {
  const { t } = useT();
  const [table, setTable] = useState<DataTable | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editingRow, setEditingRow] = useState<RowRecord | null>(null);
  const [showAddForm, setShowAddForm] = useState(false);
  const [showSchemaEditor, setShowSchemaEditor] = useState(false);
  const [confirmModal, setConfirmModal] = useState<DialogSpec | null>(null);
  const [detailRow, setDetailRow] = useState<RowRecord | null>(null);
  const [detailRefreshKey, setDetailRefreshKey] = useState(0);
  const [promptValue, setPromptValue] = useState("");

  const [vizOpen, setVizOpen] = useState(false);
  // toolbar state
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{ field: string; dir: "asc" | "desc" } | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(0);
  const [activeView, setActiveView] = useState<string>("");

  // inline editing
  const [editingCell, setEditingCell] = useState<{ rowId: string; field: string } | null>(null);
  const [cellDraft, setCellDraft] = useState<unknown>("");

  const reload = useCallback(() => {
    setError(null);
    getVaultDataTable(path)
      .then(setTable)
      .catch((e: unknown) =>
        setError(errorMessage(e)),
      );
  }, [path]);

  useEffect(() => { reload(); }, [reload]);

  // Reset paging on filter/search/path change
  useEffect(() => { setPage(0); }, [path, search, sort]);

  // Live-refresh when the agent (or another client) edits this table file.
  // Mutations route through vault.write_file → event_bus → the SSE stream
  // consumed by useVaultEvents. Debounce 200ms to coalesce a tool turn that
  // does several mutations (e.g. add_row + update_row). Skip while the user
  // is mid inline-edit so we don't blow away their cellDraft.
  const reloadTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useVaultEvents((ev) => {
    if (ev.path !== path) return;
    if (ev.type !== "vault.indexed") return;
    if (editingCell) return;
    if (reloadTimerRef.current) clearTimeout(reloadTimerRef.current);
    reloadTimerRef.current = setTimeout(() => {
      reloadTimerRef.current = null;
      reload();
    }, 200);
  });
  useEffect(() => {
    return () => {
      if (reloadTimerRef.current) clearTimeout(reloadTimerRef.current);
    };
  }, []);

  const actions = useDataTableActions({
    path, table, search, sort, hidden, activeView,
    reload, setError, setEditingRow, setShowAddForm, setShowSchemaEditor,
    setSearch, setSort, setHidden, setPage, setActiveView, setConfirmModal: (m) => { setPromptValue(""); setConfirmModal(m); },
  });

  const { fields, views, visibleFields, sorted, pageCount } = actions;
  const refLabels = useRefLabels(fields, path);

  const handleRowClick = useCallback((row: RowRecord) => {
    setDetailRow(row);
    setEditingRow(null);
    setShowAddForm(false);
  }, []);

  if (error) return <div className="at-dt-error">{error}</div>;
  if (!table) return <div className="at-dt-loading">{t("common.loading")}</div>;

  const safePage = Math.min(page, pageCount - 1);
  const pageRows = sorted.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);

  const editingValues = editingRow
    ? Object.fromEntries(fields.map((f) => [f.name, editingRow[f.name]]))
    : undefined;

  const detailRowId = detailRow ? String(detailRow._id ?? "") : null;

  return (
    <div className="at-dt-container">
      {onBack && (
        <button type="button" className="at-pill at-dt-back" onClick={onBack}>
          <ArrowLeft size={13} aria-hidden="true" /> {t("common.back")}
        </button>
      )}
      {confirmModal?.kind === "confirm" && (
        <ConfirmDialog
          open
          title={confirmModal.title}
          message={confirmModal.message}
          confirmLabel={confirmModal.confirmLabel}
          destructive={confirmModal.danger}
          onConfirm={() => void confirmModal.onSubmit("")}
          onClose={confirmModal.onCancel}
        />
      )}
      {confirmModal?.kind === "prompt" && (
        <Dialog
          open
          title={confirmModal.title}
          onClose={confirmModal.onCancel}
          actions={
            <>
              <Button variant="ghost" onClick={confirmModal.onCancel}>{t("common.cancel")}</Button>
              <Button
                variant="primary"
                disabled={!promptValue.trim()}
                onClick={() => void confirmModal.onSubmit(promptValue)}
              >
                {confirmModal.confirmLabel}
              </Button>
            </>
          }
        >
          <p style={{ margin: "0 0 var(--space-2)" }}>{confirmModal.message}</p>
          <input
            className="at-input"
            autoFocus
            value={promptValue}
            placeholder={confirmModal.placeholder}
            onChange={(e) => setPromptValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && promptValue.trim()) void confirmModal.onSubmit(promptValue);
            }}
          />
        </Dialog>
      )}
      {showSchemaEditor && (
        <SchemaEditor
          initialTitle={table.schema?.title}
          initialFields={fields}
          onSave={actions.saveSchema}
          onCancel={() => setShowSchemaEditor(false)}
        />
      )}

      <DataTableToolbar
        title={table.schema?.title}
        fields={fields}
        views={views}
        search={search}
        activeView={activeView}
        hidden={hidden}
        onSearchChange={setSearch}
        onApplyView={actions.applyView}
        onClearView={() => { setActiveView(""); setSearch(""); setSort(null); setHidden(new Set()); }}
        onSaveView={actions.saveCurrentAsView}
        onDeleteView={() => actions.deleteView(activeView)}
        onToggleHidden={(name) => setHidden((prev) => {
          const next = new Set(prev);
          if (next.has(name)) next.delete(name);
          else next.add(name);
          return next;
        })}
        onExportCSV={actions.exportCSV}
        onImportCSV={actions.importCSV}
        onOpenSchema={() => setShowSchemaEditor(true)}
        onAddRow={() => { setShowAddForm(true); setEditingRow(null); setDetailRow(null); }}
        onProposeCharts={() => setVizOpen(true)}
      />
      <ProposeWidgetsDialog path={path} open={vizOpen} onClose={() => setVizOpen(false)} />

      {showAddForm && (() => {
        const { pkName } = deriveLabelInfo(fields, table.schema.table);
        const next = suggestNextPk(actions.rows, pkName);
        const initialValues = next ? { [pkName]: next } : undefined;
        return (
          <div className="at-dt-form-panel">
            <div className="at-dt-form-heading">{t("apps.refSearch.newRow")}</div>
            <FormRenderer
              hostPath={path}
              fields={fields.filter((f) => f.kind !== "formula" && f.kind !== "rollup")}
              initialValues={initialValues}
              onSubmit={async (v) => {
                const created = await actions.handleAdd(v);
                if (created) setDetailRow(created);
              }}
              onCancel={() => setShowAddForm(false)}
              submitLabel={t("apps.rows.add")}
            />
          </div>
        );
      })()}

      {editingRow && (() => {
        const { pkName } = deriveLabelInfo(fields, table.schema.table);
        const editingRowId = editingRow[pkName] ?? editingRow._id;
        return (
          <div className="at-dt-form-panel">
            <div className="at-dt-form-heading">{t("apps.rows.editRow")}</div>
            <FormRenderer
              hostPath={path}
              fields={fields.filter((f) => f.kind !== "formula" && f.kind !== "rollup")}
              initialValues={editingValues}
              onSubmit={(v) => void actions.handleUpdate(editingRow, v)}
              onCancel={() => setEditingRow(null)}
              submitLabel={t("common.save")}
            />
            {editingRowId !== undefined && editingRowId !== "" && (
              <RelatedRowsPanel
                path={path}
                rowId={String(editingRowId)}
                onOpenTable={onOpenTable}
              />
            )}
          </div>
        );
      })()}

      <div className={`at-dt-grid-area${detailRow ? " at-dt-with-drawer" : ""}`}>
        <DataTableGrid
          visibleFields={visibleFields}
          pageRows={pageRows}
          sorted={sorted}
          rows={actions.rows}
          fields={fields}
          sort={sort}
          editingCell={editingCell}
          cellDraft={cellDraft}
          safePage={safePage}
          pageCount={pageCount}
          hostPath={path}
          selectedRowId={detailRowId}
          refLabels={refLabels}
          onToggleSort={(name) => setSort((s) => {
            if (!s || s.field !== name) return { field: name, dir: "asc" };
            if (s.dir === "asc") return { field: name, dir: "desc" };
            return null;
          })}
          onStartEdit={(rowId, f, value) => { setEditingCell({ rowId, field: f.name }); setCellDraft(value); }}
          onCellDraftChange={setCellDraft}
          onCommitEdit={() => void actions.commitInlineEdit(editingCell, cellDraft, () => setEditingCell(null))}
          onCancelEdit={() => setEditingCell(null)}
          onEditRow={(row) => { setEditingRow(row); setShowAddForm(false); setDetailRow(null); }}
          onDeleteRow={actions.handleDelete}
          onRowClick={handleRowClick}
          onPageChange={setPage}
        />
        {detailRow && table && (
          <RowDetailDrawer
            path={path}
            rowId={detailRowId ?? ""}
            row={detailRow}
            table={table}
            onClose={() => setDetailRow(null)}
            onOpenTable={onOpenTable}
            onRefresh={() => {
              getVaultDataTable(path).then((fresh) => {
                setTable(fresh);
                const id = detailRow?._id;
                if (id) {
                  const updated = fresh.rows.find((r: RowRecord) => r._id === id);
                  if (updated) setDetailRow(updated);
                }
                setDetailRefreshKey((k) => k + 1);
              }).catch(() => {});
            }}
            refreshKey={detailRefreshKey}
          />
        )}
      </div>
    </div>
  );
}
