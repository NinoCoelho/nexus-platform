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
import "./dashboard.css";

interface Props {
  folder: string;
  onOpenTable: (path: string) => void;
  onShowSchema: (folder: string) => void;
  onDeleted: () => void;
  onOpenVaultPath?: (path: string) => void;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const isComputed = (kind?: string) => kind === "formula" || kind === "rollup";

export default function DashboardView({ folder, onOpenTable, onShowSchema, onDeleted, onOpenVaultPath }: Props) {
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
      const [d, t] = await Promise.all([fetchDashboard(folder), listDatabaseTables(folder)]);
      setDashboard(d);
      setTables(t.tables);
    } catch (e) {
      setError((e as Error).message ?? "falha ao carregar o dashboard");
    }
  }, [folder]);

  useEffect(() => { void reload(); }, [reload]);

  const widgets = useDashboardWidgets({ folder, setDashboard, reload });

  const handleQuickAdd = useCallback(async (tablePath: string) => {
    try {
      const tbl = await getVaultDataTable(tablePath);
      setFormOp({
        op: {
          id: "_quickadd",
          label: `Adicionar linha em ${tbl.schema?.title ?? tablePath}`,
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
      toast(`Não foi possível carregar a tabela: ${(e as Error).message}`, "error");
    }
  }, [tables]);

  const handleFormSubmit = useCallback(async (values: Record<string, unknown>) => {
    if (!formOp) return;
    try {
      const created = await addVaultDataTableRow(formOp.op.table!, values);
      toast(`Linha adicionada em ${formOp.op.table}`, "success");
      if (formChildTables.length > 0) {
        setFormCreatedRow(created);
      } else {
        setFormOp(null);
        void reload();
      }
    } catch (e) {
      toast(`Não foi possível adicionar a linha: ${(e as Error).message}`, "error");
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
      setDeleteError(`Digite "${folderBasename}" exatamente para confirmar.`);
      return;
    }
    setDeleting(true);
    try {
      const res = await deleteDatabase(folder, folderBasename);
      toast(`"${folderBasename}" excluído (${plural(res.deleted, "arquivo removido", "arquivos removidos")})`, "success");
      closeDelete();
      onDeleted();
    } catch (e) {
      setDeleteError((e as Error).message);
    } finally {
      setDeleting(false);
    }
  }, [folder, folderBasename, typed, onDeleted]);

  if (error) return <div className="ad-root"><div className="ad-error">{error}</div></div>;
  if (!dashboard || !tables) return <div className="ad-root"><p className="ad-hint">Carregando…</p></div>;

  const totalRows = tables.reduce((sum, t) => sum + t.row_count, 0);
  const openLink = (path: string) => onOpenVaultPath?.(path.replace(/^\.\//, `${folder}/`));
  const linkName = (path: string) => path.replace(/^\.\//, "").replace(".md", "").replace(/[-_]/g, " ");
  const showIcon = !!dashboard.icon && dashboard.icon.length <= 4 && /[^\x00-\x7F]/.test(dashboard.icon);

  return (
    <div className="ad-root">
      <header className="ad-header">
        <div className="ad-title-block">
          <h1 className="ad-title">{showIcon && <span className="ad-icon">{dashboard.icon}</span>}{dashboard.title}</h1>
          <span className="ad-meta">
            {plural(tables.length, "tabela", "tabelas")} · {plural(totalRows, "linha", "linhas")}
          </span>
        </div>
        <div className="ad-actions">
          <Button variant="secondary" size="compact" onClick={() => onShowSchema(folder)} title="Mostrar o diagrama ER">
            Diagrama ER
          </Button>
          <Button
            variant="destructive"
            size="compact"
            onClick={() => { setConfirmDelete(true); setDeleteError(null); }}
            title="Excluir este banco permanentemente"
          >
            Excluir banco
          </Button>
        </div>
      </header>

      <section className="ad-section">
        <h2 className="ad-eyebrow">Tabelas</h2>
        {tables.length === 0 ? (
          <p className="ad-hint">Este banco ainda não tem tabelas. Abra o chat e peça ao agente para modelar seus dados.</p>
        ) : (
          <div className="ad-tables">
            {tables.map((t) => (
              <article key={t.path} className="ad-table-card">
                <h3 className="ad-table-title">{t.title}</h3>
                <span className="ad-table-meta">
                  {plural(t.row_count, "linha", "linhas")} · {plural(t.field_count, "coluna", "colunas")}
                </span>
                <div className="ad-table-actions">
                  <Button variant="secondary" size="compact" onClick={() => onOpenTable(t.path)}>Abrir</Button>
                  <Button variant="ghost" size="compact" onClick={() => void handleQuickAdd(t.path)}>Adição rápida</Button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <section className="ad-section">
        <h2 className="ad-eyebrow">Ações rápidas</h2>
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
            Nenhuma ação rápida ainda — converse com a skill <code>database-design</code> para sugerir algumas ou clique em <strong>+ Ação</strong>.
          </p>
        )}
      </section>

      <section className="ad-section">
        <h2 className="ad-eyebrow">Widgets</h2>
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
        />
      </section>

      {dashboard.links && (dashboard.links.boards.length > 0 || dashboard.links.calendars.length > 0) && (
        <section className="ad-section">
          <h2 className="ad-eyebrow">Processos</h2>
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
        title={`Remover "${widgets.pendingWidgetRemoval?.title ?? ""}"?`}
        message="Isto exclui o widget e o resultado salvo. A consulta se perde — recrie em + Widget."
        confirmLabel="Remover"
        destructive
        onConfirm={() => {
          const w = widgets.pendingWidgetRemoval;
          if (w) void widgets.handleRemoveWidget(w.id);
        }}
        onClose={() => widgets.setPendingWidgetRemoval(null)}
      />

      <ConfirmDialog
        open={!!ops.pendingRemoval}
        title={`Remover "${ops.pendingRemoval?.label ?? ""}"?`}
        message="Isto exclui a ação do dashboard. Você pode recriá-la em + Ação."
        confirmLabel="Remover"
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
                submitLabel={formChildTables.length > 0 ? "Salvar e continuar" : "Salvar"}
              />
            ) : (
              <div className="ad-master">
                <div className="ad-master-head">
                  <Check size={14} />
                  <span>{formOp.table.schema?.title ?? "Linha"} <strong>{parentPk}</strong></span>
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
                <h3 className="ad-eyebrow">Detalhes</h3>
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
                <Button variant="primary" onClick={handleCloseForm}>Concluir</Button>
              </div>
            )}
          </Dialog>
        );
      })()}

      <Dialog
        open={confirmDelete && !typeToConfirm}
        title={`Excluir "${folderBasename}"?`}
        onClose={closeDelete}
        actions={
          <>
            <Button variant="ghost" onClick={closeDelete}>Cancelar</Button>
            <Button variant="destructive" onClick={() => { setTypeToConfirm(true); setDeleteError(null); }}>Continuar</Button>
          </>
        }
      >
        <p style={{ margin: 0 }}>
          {`Isto removerá permanentemente ${plural(tables.length, "tabela", "tabelas")} e ${plural(totalRows, "linha", "linhas")}. Não dá para desfazer.`}
        </p>
      </Dialog>

      <Dialog
        open={confirmDelete && typeToConfirm}
        title={`Digite "${folderBasename}" para confirmar`}
        onClose={closeDelete}
        actions={
          <>
            <Button variant="ghost" onClick={closeDelete} disabled={deleting}>Cancelar</Button>
            <Button variant="destructive" onClick={() => void handleDeleteDatabase()} loading={deleting} disabled={!typed.trim()}>
              Excluir para sempre
            </Button>
          </>
        }
      >
        <Input
          label="Última verificação: digite o nome exato do banco para excluí-lo."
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
