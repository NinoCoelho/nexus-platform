// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// DataTableView — header bar with search, views, column visibility, CSV, schema, and add-row actions.

import { useRef } from "react";
import type { DataTableView } from "../api/datatable";
import type { FieldSchema } from "../types/form";
import ColumnVisibilityMenu from "./ColumnVisibilityMenu";
import { useT } from "../../../i18n";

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
  onProposeCharts?: () => void;
}

export default function DataTableToolbar({
  title, fields, views, search, activeView, hidden,
  onSearchChange, onApplyView, onClearView, onSaveView, onDeleteView,
  onToggleHidden, onExportCSV, onImportCSV, onOpenSchema, onAddRow, onProposeCharts,
}: Props) {
  const { t } = useT();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  return (
    <div className="at-dt-header">
      <span className="at-dt-title">{title ?? t("apps.toolbar.defaultTitle")}</span>
      <div className="at-dt-header-actions">
        <input
          type="search"
          className="at-search"
          placeholder={t("apps.toolbar.search")}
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
            <option value="">{t("apps.toolbar.allRows")}</option>
            {views.map((v) => <option key={v.name} value={v.name}>{v.name}</option>)}
          </select>
        )}
        <button className="at-pill" onClick={onSaveView} title={t("apps.toolbar.saveViewTitle")}>
          {t("apps.toolbar.saveView")}
        </button>
        {activeView && (
          <button
            className="at-action-btn at-action-btn--delete"
            onClick={onDeleteView}
            title={t("apps.toolbar.deleteViewTitle")}
          >
            {t("apps.toolbar.deleteView")}
          </button>
        )}
        <ColumnVisibilityMenu fields={fields} hidden={hidden} onToggle={onToggleHidden} />
        <button className="at-pill" onClick={onExportCSV} title={t("apps.toolbar.exportTitle")}>
          {t("apps.toolbar.export")}
        </button>
        <button
          className="at-pill"
          onClick={() => fileInputRef.current?.click()}
          title={t("apps.toolbar.importTitle")}
        >
          {t("apps.toolbar.import")}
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
        {onProposeCharts && (
          <button className="at-pill" onClick={onProposeCharts} title={t("vault.chart.proposeWidgets")}>
            {t("vault.chart.proposeWidgets")}
          </button>
        )}
        <button className="at-pill" onClick={onOpenSchema} title={t("apps.toolbar.editSchema")}>
          {t("apps.csv.schema")}
        </button>
        <button className="at-pill" onClick={onAddRow}>
          {t("apps.toolbar.addRow")}
        </button>
      </div>
    </div>
  );
}
