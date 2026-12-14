import { Suspense, useCallback, useState } from "react";
import { addWidget, previewWidget, type DashboardWidget, type WidgetQueryResult, type VizType } from "../api/dashboard";
import { Dialog, toast } from "../../ui";
import { Button } from "../../Button";
import { getVizComponent } from "./viz";
import type { VizConfig } from "./viz/types";
import "./widgets.css";

interface Props {
  folder: string;
  widget: DashboardWidget;
  onClose: () => void;
  onSaved: (widget: DashboardWidget) => void;
}

export default function WidgetSqlEditor({ folder, widget, onClose, onSaved }: Props) {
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
      setPreviewError((e as Error).message);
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
      toast(`"${widget.title}" salvo`, "success");
      onSaved(updated);
    } catch (e) {
      toast(`Não foi possível salvar "${widget.title}": ${(e as Error).message}`, "error");
    } finally {
      setSaving(false);
    }
  }, [sql, widget, folder, onSaved]);

  const Viz = getVizComponent(widget.viz_type);

  return (
    <Dialog
      open
      wide
      title={`Editar SQL — ${widget.title}`}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose} disabled={saving}>Cancelar</Button>
          <Button onClick={() => void handleTest()} disabled={testing || saving || !sql.trim()} loading={testing}>
            {testing ? "Testando…" : "Testar"}
          </Button>
          <Button variant="primary" onClick={() => void handleSave()} disabled={saving || !sql.trim()} loading={saving}>
            {saving ? "Salvando…" : "Salvar"}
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
        aria-label="Consulta SQL"
      />

      {previewError && <div className="aw-sql-error">{previewError}</div>}

      {previewResult && (
        <div className="aw-sql-preview">
          <div className="aw-sql-preview-head">
            {previewResult.rows.length === 0
              ? "A consulta não retornou linhas."
              : `${previewResult.row_count} ${previewResult.row_count === 1 ? "linha" : "linhas"}${previewResult.truncated ? " (truncado)" : ""}`}
          </div>
          {previewResult.rows.length > 0 && (
            <Suspense fallback={<div className="aw-hint">Carregando…</div>}>
              <Viz columns={previewResult.columns} rows={previewResult.rows} config={(widget.viz_config as VizConfig) ?? {}} />
            </Suspense>
          )}
        </div>
      )}
    </Dialog>
  );
}
