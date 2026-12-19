// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Suspense, useCallback, useState } from "react";
import { addWidget, previewWidget, type DashboardWidget, type WidgetQueryResult, type VizType } from "../api/dashboard";
import { Dialog, toast } from "../../ui";
import { Button } from "../../Button";
import { getVizComponent } from "./viz";
import type { VizConfig } from "./viz/types";
import { useT, errorMessage } from "../../../i18n";
import "./widgets.css";

interface Props {
  folder: string;
  widget: DashboardWidget;
  onClose: () => void;
  onSaved: (widget: DashboardWidget) => void;
}

export default function WidgetSqlEditor({ folder, widget, onClose, onSaved }: Props) {
  const { t } = useT();
  const [sql, setSql] = useState(widget.query ?? "");
  const [queryTables] = useState(widget.query_tables ?? []);
  const [previewResult, setPreviewResult] = useState<WidgetQueryResult | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);

  const handleTest = useCallback(async () => {
    if (!sql.trim()) return;
    setTesting(true);
    setPreviewError(null);
    setPreviewResult(null);
    try {
      const result = await previewWidget(folder, {
        query: sql,
        viz_type: widget.viz_type as VizType,
        viz_config: widget.viz_config as VizConfig | undefined,
        query_tables: queryTables.length > 0 ? queryTables : undefined,
      });
      if (result.error) setPreviewError(result.error);
      else setPreviewResult(result);
    } catch (e) {
      setPreviewError(errorMessage(e));
    } finally {
      setTesting(false);
    }
  }, [sql, folder, widget.viz_type, widget.viz_config, queryTables]);

  const handleSave = useCallback(async () => {
    if (!sql.trim()) return;
    setSaving(true);
    try {
      const updated: DashboardWidget = { ...widget, query: sql, user_defined: true };
      await addWidget(folder, updated);
      toast(t("apps.widget.saved", { title: widget.title }), "success");
      onSaved(updated);
    } catch (e) {
      toast(t("apps.widget.saveOneFailed", { title: widget.title, error: errorMessage(e) }), "error");
    } finally {
      setSaving(false);
    }
  }, [sql, widget, folder, onSaved]);

  const Viz = getVizComponent(widget.viz_type);

  return (
    <Dialog
      open
      wide
      title={t("apps.widget.sqlTitle", { title: widget.title })}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose} disabled={saving}>{t("common.cancel")}</Button>
          <Button onClick={() => void handleTest()} disabled={testing || saving || !sql.trim()} loading={testing}>
            {testing ? t("apps.widget.testing") : t("apps.widget.test")}
          </Button>
          <Button variant="primary" onClick={() => void handleSave()} disabled={saving || !sql.trim()} loading={saving}>
            {saving ? t("apps.widget.saving") : t("common.save")}
          </Button>
        </>
      }
    >
      <textarea
        className="aw-sql-textarea"
        value={sql}
        onChange={(e) => setSql(e.target.value)}
        spellCheck={false}
        autoFocus
        rows={8}
        placeholder="SELECT ..."
        aria-label={t("apps.widget.sqlAria")}
      />

      {previewError && <div className="aw-sql-error">{previewError}</div>}

      {previewResult && (
        <div className="aw-sql-preview">
          <div className="aw-sql-preview-head">
            {previewResult.rows.length === 0
              ? t("apps.widget.noRows")
              : `${t("apps.count.rows", { n: previewResult.row_count })}${previewResult.truncated ? ` ${t("apps.widget.truncated")}` : ""}`}
          </div>
          {previewResult.rows.length > 0 && (
            <Suspense fallback={<div className="aw-hint">{t("common.loading")}</div>}>
              <Viz columns={previewResult.columns} rows={previewResult.rows} config={(widget.viz_config as VizConfig) ?? {}} />
            </Suspense>
          )}
        </div>
      )}
    </Dialog>
  );
}
