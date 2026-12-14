// Data mutation and view management actions extracted from DataTableView/index.tsx.

// No react hooks are called here — this is a plain action factory.
import { evalFormula } from "../fields/formula";
import { downloadCSV, parseCSV, toCSV } from "../fields/csv";
import {
  addVaultDataTableRow,
  bulkAddVaultDataTableRows,
  deleteVaultDataTableRow,
  setVaultDataTableSchema,
  setVaultDataTableViews,
  updateVaultDataTableRow,
  type DataTable,
  type DataTableView,
} from "../api/datatable";
import type { FieldSchema } from "../types/form";
import { toast } from "../../ui";
import { cmp, coerceCSVValue, stripFormulas } from "./utils";


/** Pedido de diálogo (confirmação ou prompt de texto) renderizado pelo DataTableView. */
export interface DialogSpec {
  kind: "confirm" | "prompt";
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean;
  placeholder?: string;
  onCancel: () => void;
  onSubmit: (value: string) => void | Promise<void>;
}

type RowRecord = Record<string, unknown>;
const PAGE_SIZE = 25;

interface UseDataTableActionsOptions {
  path: string;
  table: DataTable | null;
  search: string;
  sort: { field: string; dir: "asc" | "desc" } | null;
  hidden: Set<string>;
  activeView: string;
  reload: () => void;
  setError: (msg: string | null) => void;
  setEditingRow: (row: RowRecord | null) => void;
  setShowAddForm: (show: boolean) => void;
  setShowSchemaEditor: (show: boolean) => void;
  setSearch: (s: string) => void;
  setSort: (s: { field: string; dir: "asc" | "desc" } | null) => void;
  setHidden: (h: Set<string>) => void;
  setPage: (p: number) => void;
  setActiveView: (v: string) => void;
  setConfirmModal: (m: DialogSpec | null) => void;
}

export function useDataTableActions({
  path,
  table,
  search,
  sort,
  hidden,
  activeView,
  reload,
  setError,
  setEditingRow,
  setShowAddForm,
  setShowSchemaEditor,
  setSearch,
  setSort,
  setHidden,
  setPage,
  setActiveView,
  setConfirmModal,
}: UseDataTableActionsOptions) {
  const fields: FieldSchema[] = table?.schema?.fields ?? [];
  const rows = table?.rows ?? [];
  const views = table?.views ?? [];
  const visibleFields = fields.filter((f) => !hidden.has(f.name));

  // Compute enriched rows (formula evaluation)
  const enriched = rows.map((r) => {
    const out = { ...r };
    for (const f of fields) {
      if (f.kind === "formula" && f.formula) {
        out[f.name] = evalFormula(f.formula, out);
      }
    }
    return out;
  });

  // Filter
  const q = search.trim().toLowerCase();
  const searched = q
    ? enriched.filter((r) =>
        fields.some((f) => {
          const v = r[f.name];
          if (v == null) return false;
          return String(v).toLowerCase().includes(q);
        }),
      )
    : enriched;

  // Sort
  const sorted = sort
    ? [...searched].sort((a, b) => cmp(a[sort.field], b[sort.field]) * (sort.dir === "asc" ? 1 : -1))
    : searched;

  // Paginate
  const pageCount = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE));

  // Mutations
  async function handleAdd(values: RowRecord): Promise<RowRecord | null> {
    try {
      const created = await addVaultDataTableRow(path, stripFormulas(values, fields));
      setShowAddForm(false);
      reload();
      return created;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao salvar linha");
      return null;
    }
  }

  async function handleUpdate(editingRow: RowRecord | null, values: RowRecord) {
    if (!editingRow) return;
    const rowId = String(editingRow._id ?? "");
    try {
      await updateVaultDataTableRow(path, rowId, stripFormulas(values, fields));
      setEditingRow(null);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao salvar linha");
    }
  }

  function handleDelete(rowId: string) {
    setConfirmModal({
      kind: "confirm",
      title: "Excluir linha?",
      message: "Esta linha será removida permanentemente.",
      confirmLabel: "Excluir",
      danger: true,
      onCancel: () => setConfirmModal(null),
      onSubmit: async () => {
        setConfirmModal(null);
        try {
          await deleteVaultDataTableRow(path, rowId);
          reload();
        } catch (e) {
          setError(e instanceof Error ? e.message : "Falha ao excluir linha");
        }
      },
    });
  }

  async function commitInlineEdit(editingCell: { rowId: string; field: string } | null, cellDraft: unknown, onCancelEdit: () => void) {
    if (!editingCell) return;
    const { rowId, field } = editingCell;
    onCancelEdit();
    try {
      await updateVaultDataTableRow(path, rowId, { [field]: cellDraft });
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao salvar linha");
    }
  }

  // Schema editor
  async function saveSchema(title: string, newFields: FieldSchema[]) {
    try {
      await setVaultDataTableSchema(path, { title: title || undefined, fields: newFields });
      setShowSchemaEditor(false);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao atualizar esquema");
    }
  }

  // CSV
  function exportCSV() {
    const headers = visibleFields.map((f) => f.name);
    const csv = toCSV(headers, sorted as RowRecord[]);
    const filename = (path.split("/").pop() ?? "table").replace(/\.md$/, "") + ".csv";
    downloadCSV(filename, csv);
  }

  function importCSV(file: File) {
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const { headers, rows: csvRows } = parseCSV(String(reader.result ?? ""));
        if (csvRows.length === 0) { setError("O CSV não tem linhas de dados"); return; }
        const knownNames = new Set(fields.map((f) => f.name));
        const cleaned = csvRows.map((r) => {
          const obj: RowRecord = {};
          for (const h of headers) {
            if (knownNames.has(h)) obj[h] = coerceCSVValue(r[h], fields.find((f) => f.name === h));
          }
          return obj;
        });
        await bulkAddVaultDataTableRows(path, cleaned);
        toast(`${cleaned.length} linhas importadas`, "success");
        reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : "Falha ao importar");
      }
    };
    reader.readAsText(file);
  }

  // Views
  function applyView(v: DataTableView) {
    setActiveView(v.name);
    setSearch(v.filter ?? "");
    setSort(v.sort ?? null);
    setHidden(new Set(v.hidden ?? []));
    setPage(0);
  }

  function saveCurrentAsView() {
    setConfirmModal({
      kind: "prompt",
      title: "Salvar visão",
      message: "Salvar o filtro, a ordenação e as colunas atuais como uma visão chamada:",
      confirmLabel: "Salvar",
      placeholder: "Nome da visão…",
      onCancel: () => setConfirmModal(null),
      onSubmit: async (name: string) => {
        setConfirmModal(null);
        if (!name.trim()) return;
        const view: DataTableView = {
          name: name.trim(),
          filter: search || undefined,
          sort: sort ?? undefined,
          hidden: hidden.size > 0 ? Array.from(hidden) : undefined,
        };
        const next = [...views.filter((v) => v.name !== view.name), view];
        try {
          await setVaultDataTableViews(path, next);
          setActiveView(view.name);
          toast(`Visão salva: ${view.name}`, "success");
          reload();
        } catch (e) {
          setError(e instanceof Error ? e.message : "Falha ao salvar visão");
        }
      },
    });
  }

  async function deleteView(name: string) {
    const next = views.filter((v) => v.name !== name);
    try {
      await setVaultDataTableViews(path, next);
      if (activeView === name) setActiveView("");
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Falha ao excluir visão");
    }
  }

  return {
    fields, rows, views, visibleFields, enriched, searched, sorted, pageCount,
    handleAdd, handleUpdate, handleDelete, commitInlineEdit,
    saveSchema, exportCSV, importCSV, applyView, saveCurrentAsView, deleteView,
  };
}

