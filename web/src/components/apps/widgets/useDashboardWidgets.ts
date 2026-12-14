import { useCallback, useState } from "react";
import { addWidget, deleteWidget, designWidget, type Dashboard, type DashboardWidget } from "../api/dashboard";
import { toast } from "../../ui";

interface UseDashboardWidgetsParams {
  folder: string;
  setDashboard: React.Dispatch<React.SetStateAction<Dashboard | null>>;
  reload: () => Promise<void>;
  /** Aceito por compatibilidade com o original; o toast agora é global. */
  toast?: unknown;
}

const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));

export function useDashboardWidgets({ folder, setDashboard, reload }: UseDashboardWidgetsParams) {
  const [showWidgetWizard, setShowWidgetWizard] = useState(false);
  const [editingWidget, setEditingWidget] = useState<DashboardWidget | null>(null);
  const [sqlEditWidget, setSqlEditWidget] = useState<DashboardWidget | null>(null);
  const [aiFixContext, setAiFixContext] = useState<{ widget: DashboardWidget; error: string } | null>(null);
  const [pendingWidgetRemoval, setPendingWidgetRemoval] = useState<DashboardWidget | null>(null);

  const handleEditWidget = useCallback(async (widget: DashboardWidget) => {
    try {
      const next = await addWidget(folder, widget);
      setDashboard(next);
      setShowWidgetWizard(false);
      setEditingWidget(null);
      toast(`"${widget.title}" salvo`, "success");
    } catch (e) {
      toast(`Não foi possível salvar o widget: ${errMsg(e)}`, "error");
    }
  }, [folder, setDashboard]);

  const handleDesignWidget = useCallback((widget: DashboardWidget) => {
    const goal = widget.prompt || `Redesenhe o widget "${widget.title}" com uma consulta e visualização melhores`;
    void (async () => {
      try {
        await designWidget(folder, widget.id, goal);
        toast(`Projetando "${widget.title}"… o agente está analisando o esquema e planejando a consulta.`, "success");
      } catch (e) {
        toast(`Não foi possível iniciar o redesenho: ${errMsg(e)}`, "error");
      }
    })();
  }, [folder]);

  const handleSqlEditSave = useCallback(async (widget: DashboardWidget) => {
    try {
      const next = await addWidget(folder, widget);
      setDashboard(next);
      setSqlEditWidget(null);
      toast(`"${widget.title}" salvo`, "success");
    } catch (e) {
      toast(`Não foi possível salvar o widget: ${errMsg(e)}`, "error");
    }
  }, [folder, setDashboard]);

  const handleResizeWidget = useCallback(async (widget: DashboardWidget, size: "sm" | "md" | "lg") => {
    if (widget.size === size) return;
    setDashboard((d) =>
      d ? { ...d, widgets: (d.widgets ?? []).map((w) => (w.id === widget.id ? { ...w, size } : w)) } : d,
    );
    try {
      const next = await addWidget(folder, { ...widget, size });
      setDashboard(next);
    } catch (e) {
      toast(`Não foi possível redimensionar o widget: ${errMsg(e)}`, "error");
      void reload();
    }
  }, [folder, reload, setDashboard]);

  const handleRemoveWidget = useCallback(async (widgetId: string) => {
    try {
      const next = await deleteWidget(folder, widgetId);
      setDashboard(next);
    } catch (e) {
      toast(`Não foi possível remover o widget: ${errMsg(e)}`, "error");
    }
  }, [folder, setDashboard]);

  return {
    showWidgetWizard,
    setShowWidgetWizard,
    editingWidget,
    setEditingWidget,
    sqlEditWidget,
    setSqlEditWidget,
    aiFixContext,
    setAiFixContext,
    pendingWidgetRemoval,
    setPendingWidgetRemoval,
    handleEditWidget,
    handleDesignWidget,
    handleSqlEditSave,
    handleResizeWidget,
    handleRemoveWidget,
  };
}
