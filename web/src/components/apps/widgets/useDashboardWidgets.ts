// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useState } from "react";
import { addWidget, deleteWidget, designWidget, type Dashboard, type DashboardWidget } from "../api/dashboard";
import { toast } from "../../ui";
import { t, errorMessage } from "../../../i18n";

interface UseDashboardWidgetsParams {
  folder: string;
  setDashboard: React.Dispatch<React.SetStateAction<Dashboard | null>>;
  reload: () => Promise<void>;
  /** Accepted for compatibility with the original; the toast is now global. */
  toast?: unknown;
}

const errMsg = errorMessage;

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
      toast(t("apps.widget.saved", { title: widget.title }), "success");
    } catch (e) {
      toast(t("apps.widget.saveFailed", { error: errMsg(e) }), "error");
    }
  }, [folder, setDashboard]);

  const handleDesignWidget = useCallback((widget: DashboardWidget) => {
    const goal = widget.prompt || t("apps.widget.redesignGoal", { title: widget.title });
    void (async () => {
      try {
        await designWidget(folder, widget.id, goal);
        toast(t("apps.widget.designing", { title: widget.title }), "success");
      } catch (e) {
        toast(t("apps.widget.redesignFailed", { error: errMsg(e) }), "error");
      }
    })();
  }, [folder]);

  const handleSqlEditSave = useCallback(async (widget: DashboardWidget) => {
    try {
      const next = await addWidget(folder, widget);
      setDashboard(next);
      setSqlEditWidget(null);
      toast(t("apps.widget.saved", { title: widget.title }), "success");
    } catch (e) {
      toast(t("apps.widget.saveFailed", { error: errMsg(e) }), "error");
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
      toast(t("apps.widget.resizeFailed", { error: errMsg(e) }), "error");
      void reload();
    }
  }, [folder, reload, setDashboard]);

  const handleRemoveWidget = useCallback(async (widgetId: string) => {
    try {
      const next = await deleteWidget(folder, widgetId);
      setDashboard(next);
    } catch (e) {
      toast(t("apps.widget.removeFailed", { error: errMsg(e) }), "error");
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
