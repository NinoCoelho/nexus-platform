// DataTableView — header bar with search, views, column visibility, CSV, schema, and add-row actions.

import { useRef } from "react";
import type { DataTableView } from "../api/datatable";
import type { FieldSchema } from "../types/form";
import ColumnVisibilityMenu from "./ColumnVisibilityMenu";

interface Props {
  title: string | undefined;
  fields: FieldSchema[];
  views: DataTableView[];
  search: string;
  activeView: string;
  hidden: Set<string>;
  onSearchChange: (v: string) => void;
  onApplyView: (v: DataTableView) => void;
  onClearView: () => void;
  onSaveView: () => void;
  onDeleteView: () => void;
  onToggleHidden: (name: string) => void;
  onExportCSV: () => void;
  onImportCSV: (file: File) => void;
  onOpenSchema: () => void;
  onAddRow: () => void;
}

export default function DataTableToolbar({
  title, fields, views, search, activeView, hidden,
  onSearchChange, onApplyView, onClearView, onSaveView, onDeleteView,
  onToggleHidden, onExportCSV, onImportCSV, onOpenSchema, onAddRow,
}: Props) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  return (
    <div className="at-dt-header">
      <span className="at-dt-title">{title ?? "Tabela de Dados"}</span>
      <div className="at-dt-header-actions">
        <input
          type="search"
          className="at-search"
          placeholder="Buscar…"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
        />
        {views.length > 0 && (
          <select
            className="at-search at-dt-view-select"
            value={activeView}
            onChange={(e) => {
              const v = views.find((x) => x.name === e.target.value);
              if (v) onApplyView(v);
              else onClearView();
            }}
          >
            <option value="">Todas as linhas</option>
            {views.map((v) => <option key={v.name} value={v.name}>{v.name}</option>)}
          </select>
        )}
        <button className="at-pill" onClick={onSaveView} title="Salvar filtro/ordenação atual como visão">
          Salvar visão
        </button>
        {activeView && (
          <button
            className="at-action-btn at-action-btn--delete"
            onClick={onDeleteView}
            title="Excluir a visão ativa"
          >
            Excluir visão
          </button>
        )}
        <ColumnVisibilityMenu fields={fields} hidden={hidden} onToggle={onToggleHidden} />
        <button className="at-pill" onClick={onExportCSV} title="Baixar como CSV">
          Exportar
        </button>
        <button
          className="at-pill"
          onClick={() => fileInputRef.current?.click()}
          title="Importar linhas de CSV"
        >
          Importar
        </button>
        <input
          ref={fileInputRef}
          type="file"
          accept=".csv,text/csv"
          style={{ display: "none" }}
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) onImportCSV(f);
            e.target.value = "";
          }}
        />
        <button className="at-pill" onClick={onOpenSchema} title="Editar esquema">
          Esquema
        </button>
        <button className="at-pill" onClick={onAddRow}>
          + Adicionar Linha
        </button>
      </div>
    </div>
  );
}
