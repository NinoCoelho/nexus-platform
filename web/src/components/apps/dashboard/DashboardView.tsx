// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Dashboard de um banco de dados (pasta com `_data.md`): tabelas, ações
 * rápidas, widgets, links para quadros/calendários, assistente de IA e chat.
 */
import { useCallback, useEffect, useState } from "react";
import { Calendar, Check, ClipboardList } from "lucide-react";
import {
  fetchDashboard,
  deleteDatabase,
  type Dashboard,
  type DashboardOperation,
} from "../api/dashboard";
import {
  listDatabaseTables,
  getVaultDataTable,
  addVaultDataTableRow,
  type DatabaseTableSummary,
  type DataTable,
} from "../api/datatable";
import FormRenderer from "../form/FormRenderer";
import { deriveLabelInfo, suggestNextPk, resolveRefPath } from "../fields/refOptions";
import WidgetGrid from "../widgets/WidgetGrid";
import PublishWidgetDialog from "../../dashboards/PublishWidgetDialog";
import { useDashboardsAllowed } from "../../dashboards/useDashboardsAllowed";
import WidgetSqlEditor from "../widgets/WidgetSqlEditor";
import { useDashboardWidgets } from "../widgets/useDashboardWidgets";
import { Button } from "../../Button";
import { Input } from "../../Input";
import { ConfirmDialog, Dialog, toast } from "../../ui";
import OperationChips from "./operations/OperationChips";
import AddOperationModal from "./operations/AddOperationModal";
import PlanReviewModal from "./operations/PlanReviewModal";
import { useDashboardOperations } from "./operations/useDashboardOperations";
import Wizard from "./Wizard";
import AppChat from "./AppChat";
import ActivityModal from "./ActivityModal";
import QuickAddChildForm from "./QuickAdd";
import { deleteSession } from "./session";
import { useT, errorMessage } from "../../../i18n";
import "./dashboard.css";

interface Props {
  folder: string;
  onOpenTable: (path: string) => void;
  onShowSchema: (folder: string) => void;
  onDeleted: () => void;
  onOpenVaultPath?: (path: string) => void;
}

const isComputed = (kind?: string) => kind === "formula" || kind === "rollup";

export default function DashboardView({ folder, onOpenTable, onShowSchema, onDeleted, onOpenVaultPath }: Props) {
  const { t } = useT();
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [tables, setTables] = useState<DatabaseTableSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formOp, setFormOp] = useState<{ op: DashboardOperation; table: DataTable } | null>(null);
  const [formCreatedRow, setFormCreatedRow] = useState<Record<string, unknown> | null>(null);
  const [formChildTables, setFormChildTables] = useState<{ path: string; table: DataTable; fkField: string }[]>([]);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [typeToConfirm, setTypeToConfirm] = useState(false);
  const [typed, setTyped] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const ops = useDashboardOperations({
    folder,
    setDashboard,
    onFormOp: useCallback((op: DashboardOperation, table: DataTable) => {
      setFormOp({ op, table });
      setFormCreatedRow(null);
      setFormChildTables([]);
    }, []),
  });

  const reload = useCallback(async () => {
    setError(null);
    try {
      const [d, tl] = await Promise.all([fetchDashboard(folder), listDatabaseTables(folder)]);
      setDashboard(d);
      setTables(tl.tables);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [folder]);

  useEffect(() => { void reload(); }, [reload]);

  const widgets = useDashboardWidgets({ folder, setDashboard, reload });
  const dashboardsAllowed = useDashboardsAllowed();
  const [publishWidget, setPublishWidget] = useState<{ id: string; title?: string } | null>(null);

  const handleQuickAdd = useCallback(async (tablePath: string) => {
    try {
      const tbl = await getVaultDataTable(tablePath);
      setFormOp({
        op: {
          id: "_quickadd",
          label: t("apps.dash.addRowIn", { table: tbl.schema?.title ?? tablePath }),
          kind: "form",
          prompt: "",
          table: tablePath,
        },
        table: tbl,
      });
      setFormCreatedRow(null);
      setFormChildTables([]);
      if (!tables) return;
      // Tabelas filhas: as que têm uma ref (1:N) apontando para esta.
      const children: { path: string; table: DataTable; fkField: string }[] = [];
      for (const sibling of tables) {
        if (sibling.path === tablePath) continue;
        try {
          const sibTbl = await getVaultDataTable(sibling.path);
          for (const f of sibTbl.schema.fields) {
            if (f.kind === "ref" && f.cardinality !== "many" && resolveRefPath(sibling.path, f.target_table ?? "") === tablePath) {
              children.push({ path: sibling.path, table: sibTbl, fkField: f.name });
              break;
            }
          }
        } catch { /* ignora tabela ilegível */ }
      }
      setFormChildTables(children);
    } catch (e) {
      toast(t("apps.dash.loadTableFailed", { error: errorMessage(e) }), "error");
    }
  }, [tables, t]);

  const handleFormSubmit = useCallback(async (values: Record<string, unknown>) => {
    if (!formOp) return;
    try {
      const created = await addVaultDataTableRow(formOp.op.table!, values);
      toast(t("apps.dash.rowAddedIn", { table: formOp.op.table ?? "" }), "success");
      if (formChildTables.length > 0) {
        setFormCreatedRow(created);
      } else {
        setFormOp(null);
        void reload();
      }
    } catch (e) {
      toast(t("apps.dash.addRowFailed", { error: errorMessage(e) }), "error");
    }
  }, [formOp, formChildTables.length, reload]);

  const handleCloseForm = useCallback(() => {
    setFormOp(null);
    setFormCreatedRow(null);
    void reload();
  }, [reload]);

  const folderBasename = folder.split("/").pop() || folder || "(raiz)";

  const closeDelete = () => {
    setTypeToConfirm(false);
    setConfirmDelete(false);
    setTyped("");
    setDeleteError(null);
  };

  const handleDeleteDatabase = useCallback(async () => {
    if (typed.trim() !== folderBasename) {
      setDeleteError(t("apps.dash.typeExact", { name: folderBasename }));
      return;
    }
    setDeleting(true);
    try {
      const res = await deleteDatabase(folder, folderBasename);
      toast(t("apps.dash.deleted", { name: folderBasename, files: t("apps.count.filesRemoved", { n: res.deleted }) }), "success");
      closeDelete();
      onDeleted();
    } catch (e) {
      setDeleteError(errorMessage(e));
    } finally {
      setDeleting(false);
    }
  }, [folder, folderBasename, typed, onDeleted]);

  if (error) return <div className="ad-root"><div className="ad-error">{error}</div></div>;
  if (!dashboard || !tables) return <div className="ad-root"><p className="ad-hint">{t("common.loading")}</p></div>;

  const totalRows = tables.reduce((sum, tb) => sum + tb.row_count, 0);
  const openLink = (path: string) => onOpenVaultPath?.(path.replace(/^\.\//, `${folder}/`));
  const linkName = (path: string) => path.replace(/^\.\//, "").replace(".md", "").replace(/[-_]/g, " ");
  const showIcon = !!dashboard.icon && dashboard.icon.length <= 4 && /[^\x00-\x7F]/.test(dashboard.icon);

  return (
    <div className="ad-root">
      <header className="ad-header">
        <div className="ad-title-block">
          <h1 className="ad-title">{showIcon && <span className="ad-icon">{dashboard.icon}</span>}{dashboard.title}</h1>
          <span className="ad-meta">
            {t("apps.count.tables", { n: tables.length })} · {t("apps.count.rows", { n: totalRows })}
          </span>
        </div>
        <div className="ad-actions">
          <Button variant="secondary" size="compact" onClick={() => onShowSchema(folder)} title={t("apps.dash.showEr")}>
            {t("apps.dash.er")}
          </Button>
          <Button
            variant="destructive"
            size="compact"
            onClick={() => { setConfirmDelete(true); setDeleteError(null); }}
            title={t("apps.dash.deleteDbTitle")}
          >
            {t("apps.dash.deleteDb")}
          </Button>
        </div>
      </header>

      <section className="ad-section">
        <h2 className="ad-eyebrow">{t("apps.dash.tables")}</h2>
        {tables.length === 0 ? (
          <p className="ad-hint">{t("apps.dash.noTables")}</p>
        ) : (
          <div className="ad-tables">
            {tables.map((tb) => (
              <article key={tb.path} className="ad-table-card">
                <h3 className="ad-table-title">{tb.title}</h3>
                <span className="ad-table-meta">
                  {t("apps.count.rows", { n: tb.row_count })} · {t("apps.count.columns", { n: tb.field_count })}
                </span>
                <div className="ad-table-actions">
                  <Button variant="secondary" size="compact" onClick={() => onOpenTable(tb.path)}>{t("apps.dash.open")}</Button>
                  <Button variant="ghost" size="compact" onClick={() => void handleQuickAdd(tb.path)}>{t("apps.dash.quickAdd")}</Button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <section className="ad-section">
        <h2 className="ad-eyebrow">{t("apps.dash.quickActions")}</h2>
        <OperationChips
          operations={dashboard.operations}
          runState={ops.runState}
          onRunOperation={(op) => void ops.handleRunOperation(op)}
          onOpenRun={ops.handleOpenRun}
          onAddOperation={() => ops.setShowAddOp(true)}
          onAddOperationWizard={() => ops.setShowOpWizard(true)}
          onRemoveOperation={(id) => {
            const op = dashboard.operations.find((o) => o.id === id);
            if (op) ops.setPendingRemoval(op);
          }}
        />
        {dashboard.operations.length === 0 && (
          <p className="ad-hint">
            {(() => {
              const [a, b, c] = t("apps.dash.noOps", { skill: "\u0000", action: "\u0001" }).split(/[\u0000\u0001]/);
              return <>{a}<code>database-design</code>{b}<strong>{t("apps.ops.addAction")}</strong>{c}</>;
            })()}
          </p>
        )}
      </section>

      <section className="ad-section">
        <h2 className="ad-eyebrow">{t("apps.dash.widgets")}</h2>
        <WidgetGrid
          folder={folder}
          widgets={dashboard.widgets ?? []}
          onAddWizard={() => widgets.setShowWidgetWizard(true)}
          onEdit={(w) => widgets.setEditingWidget(w)}
          onRemove={(id) => {
            const w = (dashboard.widgets ?? []).find((x) => x.id === id);
            if (w) widgets.setPendingWidgetRemoval(w);
          }}
          onResize={widgets.handleResizeWidget}
          onDesign={widgets.handleDesignWidget}
          onSqlEdit={(w) => widgets.setSqlEditWidget(w)}
          onAIFix={(w, err) => widgets.setAiFixContext({ widget: w, error: err })}
          onPublish={dashboardsAllowed ? (w) => setPublishWidget(w) : undefined}
        />
        <PublishWidgetDialog
          open={!!publishWidget}
          folder={folder}
          widgetId={publishWidget?.id ?? ""}
          widgetTitle={publishWidget?.title}
          onClose={() => setPublishWidget(null)}
        />
      </section>

      {dashboard.links && (dashboard.links.boards.length > 0 || dashboard.links.calendars.length > 0) && (
        <section className="ad-section">
          <h2 className="ad-eyebrow">{t("apps.dash.processes")}</h2>
          <div className="ad-links">
            {dashboard.links.boards.map((path) => (
              <button key={path} className="ad-link" onClick={() => openLink(path)}>
                <ClipboardList size={15} /> <span>{linkName(path)}</span>
              </button>
            ))}
            {dashboard.links.calendars.map((path) => (
              <button key={path} className="ad-link" onClick={() => openLink(path)}>
                <Calendar size={15} /> <span>{linkName(path)}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      <ConfirmDialog
        open={!!widgets.pendingWidgetRemoval}
        title={t("apps.dash.removeTitle", { name: widgets.pendingWidgetRemoval?.title ?? "" })}
        message={t("apps.dash.removeWidgetMsg")}
        confirmLabel={t("apps.dash.remove")}
        destructive
        onConfirm={() => {
          const w = widgets.pendingWidgetRemoval;
          if (w) void widgets.handleRemoveWidget(w.id);
        }}
        onClose={() => widgets.setPendingWidgetRemoval(null)}
      />

      <ConfirmDialog
        open={!!ops.pendingRemoval}
        title={t("apps.dash.removeTitle", { name: ops.pendingRemoval?.label ?? "" })}
        message={t("apps.dash.removeOpMsg")}
        confirmLabel={t("apps.dash.remove")}
        destructive
        onConfirm={() => {
          const op = ops.pendingRemoval;
          if (op) void ops.handleRemoveOperation(op.id);
        }}
        onClose={() => ops.setPendingRemoval(null)}
      />

      {ops.showAddOp && (
        <AddOperationModal folder={folder} tables={tables} onSubmit={ops.handleAddOperation} onCancel={() => ops.setShowAddOp(false)} />
      )}

      {(widgets.showWidgetWizard || widgets.editingWidget) && !widgets.aiFixContext && (
        <Wizard
          folder={folder}
          kind="widget"
          editing={widgets.editingWidget}
          onApproveWidget={async (w) => { await widgets.handleEditWidget(w); }}
          onCancel={() => {
            widgets.setShowWidgetWizard(false);
            widgets.setEditingWidget(null);
          }}
        />
      )}

      {widgets.aiFixContext && (
        <Wizard
          folder={folder}
          kind="widget"
          initialGoal={
            `Fix the widget "${widgets.aiFixContext.widget.title}". The query failed with this error:\n` +
            `${widgets.aiFixContext.error}\n\n` +
            `Current query:\n${widgets.aiFixContext.widget.query}\n\n` +
            `Please output a corrected nexus-widget-proposal with a working SQL query. ` +
            `Keep the same viz_type ("${widgets.aiFixContext.widget.viz_type}") and widget id ("${widgets.aiFixContext.widget.id}").`
          }
          onApproveWidget={async (w) => {
            await widgets.handleEditWidget(w);
            widgets.setAiFixContext(null);
          }}
          onCancel={() => widgets.setAiFixContext(null)}
        />
      )}

      {widgets.sqlEditWidget && (
        <WidgetSqlEditor
          folder={folder}
          widget={widgets.sqlEditWidget}
          onClose={() => widgets.setSqlEditWidget(null)}
          onSaved={widgets.handleSqlEditSave}
        />
      )}

      {ops.showOpWizard && (
        <Wizard
          folder={folder}
          kind="operation"
          onApproveOperation={async (op) => {
            await ops.handleAddOperation(op);
            ops.setShowOpWizard(false);
          }}
          onCancel={() => ops.setShowOpWizard(false)}
        />
      )}

      {ops.planReview && (
        <PlanReviewModal
          operation={ops.planReview.op}
          sessionId={ops.planReview.sessionId}
          onApprove={(approved) => ops.handleApprovePlan(ops.planReview!.op, approved)}
          onCancel={() => ops.setPlanReview(null)}
        />
      )}

      {formOp && (() => {
        const { pkName } = deriveLabelInfo(formOp.table.schema.fields, formOp.table.schema.table ?? null);
        const suggested = suggestNextPk(formOp.table.rows, pkName);
        const initialValues: Record<string, unknown> = {
          ...(suggested ? { [pkName]: suggested } : {}),
          ...(formOp.op.prefill ?? {}),
        };
        const parentPk = formCreatedRow ? String(formCreatedRow[pkName] ?? "") : "";
        const fields = formOp.table.schema.fields.filter((f) => !isComputed(f.kind));
        return (
          <Dialog open wide title={formOp.op.label} onClose={handleCloseForm}>
            {!formCreatedRow ? (
              <FormRenderer
                hostPath={formOp.op.table!}
                fields={fields}
                initialValues={initialValues}
                onSubmit={(v) => void handleFormSubmit(v)}
                onCancel={handleCloseForm}
                submitLabel={formChildTables.length > 0 ? t("apps.dash.saveContinue") : t("common.save")}
              />
            ) : (
              <div className="ad-master">
                <div className="ad-master-head">
                  <Check size={14} />
                  <span>{formOp.table.schema?.title ?? t("apps.dash.rowFallback")} <strong>{parentPk}</strong></span>
                </div>
                <dl className="ad-master-fields">
                  {fields.filter((f) => f.name !== "_id").map((f) => (
                    <div key={f.name}>
                      <dt>{f.label ?? f.name}</dt>
                      <dd>{String(formCreatedRow[f.name] ?? "—")}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
            {formChildTables.length > 0 && (
              <div className="ad-details">
                <h3 className="ad-eyebrow">{t("apps.dash.details")}</h3>
                {formChildTables.map((child) => (
                  <div key={child.path} className="ad-child-group">
                    <div className="ad-child-title">{child.table.schema?.title ?? child.path}</div>
                    <QuickAddChildForm
                      childPath={child.path}
                      fields={child.table.schema.fields.filter((f) => !isComputed(f.kind ?? "text"))}
                      fkField={child.fkField}
                      parentPk={parentPk}
                      disabled={!formCreatedRow}
                      existingRows={child.table.rows}
                      onAdded={() => void reload()}
                    />
                  </div>
                ))}
              </div>
            )}
            {formCreatedRow && (
              <div className="dialog-actions">
                <Button variant="primary" onClick={handleCloseForm}>{t("apps.dash.done")}</Button>
              </div>
            )}
          </Dialog>
        );
      })()}

      <Dialog
        open={confirmDelete && !typeToConfirm}
        title={t("apps.dash.deleteTitle", { name: folderBasename })}
        onClose={closeDelete}
        actions={
          <>
            <Button variant="ghost" onClick={closeDelete}>{t("common.cancel")}</Button>
            <Button variant="destructive" onClick={() => { setTypeToConfirm(true); setDeleteError(null); }}>{t("apps.dash.continue")}</Button>
          </>
        }
      >
        <p style={{ margin: 0 }}>
          {t("apps.dash.deleteWarn", { tables: t("apps.count.tables", { n: tables.length }), rows: t("apps.count.rows", { n: totalRows }) })}
        </p>
      </Dialog>

      <Dialog
        open={confirmDelete && typeToConfirm}
        title={t("apps.dash.typeTitle", { name: folderBasename })}
        onClose={closeDelete}
        actions={
          <>
            <Button variant="ghost" onClick={closeDelete} disabled={deleting}>{t("common.cancel")}</Button>
            <Button variant="destructive" onClick={() => void handleDeleteDatabase()} loading={deleting} disabled={!typed.trim()}>
              {t("apps.dash.deleteForever")}
            </Button>
          </>
        }
      >
        <Input
          label={t("apps.dash.lastCheck")}
          value={typed}
          onChange={(e) => { setTyped(e.target.value); setDeleteError(null); }}
          onKeyDown={(e) => { if (e.key === "Enter") void handleDeleteDatabase(); }}
          placeholder={folderBasename}
          error={deleteError ?? undefined}
          autoFocus
        />
      </Dialog>

      <AppChat folder={folder} databaseTitle={dashboard.title} onTurnComplete={() => void reload()} />

      {ops.openRun && (
        <ActivityModal
          sessionId={ops.openRun.state.sessionId}
          title={ops.openRun.op.label}
          status={ops.openRun.state.status}
          onClose={() => {
            const closed = ops.openRun!;
            ops.setOpenRun(null);
            if (closed.state.status !== "running") {
              ops.setRunState((s) => {
                if (s[closed.op.id]?.sessionId !== closed.state.sessionId) return s;
                const { [closed.op.id]: _gone, ...rest } = s;
                void _gone;
                return rest;
              });
              void deleteSession(closed.state.sessionId).catch(() => {});
            }
          }}
        />
      )}
    </div>
  );
}
