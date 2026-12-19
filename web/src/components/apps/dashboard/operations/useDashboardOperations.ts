// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  addOperation,
  deleteOperation,
  runOperation,
  planOperation,
  executeOperation,
  fetchRunHistory,
  type Dashboard,
  type DashboardOperation,
} from "../../api/dashboard";
import { getVaultDataTable, type DataTable } from "../../api/datatable";
import { toast } from "../../../ui";
import { t, errorMessage } from "../../../../i18n";
import { deleteSession, subscribeSession } from "../session";
import type { OpRunState } from "./OperationChips";

interface Params {
  folder: string;
  setDashboard: React.Dispatch<React.SetStateAction<Dashboard | null>>;
  onFormOp: (op: DashboardOperation, table: DataTable) => void;
}

const errMsg = errorMessage;

export function useDashboardOperations({ folder, setDashboard, onFormOp }: Params) {
  const [runState, setRunState] = useState<Record<string, OpRunState>>({});
  const [openRun, setOpenRun] = useState<{ op: DashboardOperation; state: OpRunState } | null>(null);
  const [pendingRemoval, setPendingRemoval] = useState<DashboardOperation | null>(null);
  const [planReview, setPlanReview] = useState<{ op: DashboardOperation; sessionId: string } | null>(null);
  const [showAddOp, setShowAddOp] = useState(false);
  const [showOpWizard, setShowOpWizard] = useState(false);

  const runSubs = useRef<Record<string, () => void>>({});

  useEffect(() => () => {
    Object.values(runSubs.current).forEach((close) => close());
  }, []);

  // Última execução com falha de cada operação sobrevive ao recarregar.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const history = await fetchRunHistory(folder);
        if (cancelled) return;
        const next: Record<string, OpRunState> = {};
        for (const r of history.runs) {
          if (r.status === "failed") {
            next[r.op_id] = { sessionId: r.session_id, status: "failed", error: r.error ?? undefined };
          } else {
            void deleteSession(r.session_id).catch(() => {});
          }
        }
        setRunState((prev) => {
          const merged: Record<string, OpRunState> = { ...next };
          for (const [opId, state] of Object.entries(prev)) {
            if (state.status === "running") merged[opId] = state;
          }
          return merged;
        });
      } catch {
        /* histórico é opcional */
      }
    })();
    return () => { cancelled = true; };
  }, [folder]);

  const trackChatOpSession = useCallback((op: DashboardOperation, sessionId: string) => {
    runSubs.current[op.id]?.();
    delete runSubs.current[op.id];
    setRunState((s) => ({ ...s, [op.id]: { sessionId, status: "running" } }));
    let settled = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const settle = (status: unknown, err: unknown) => {
      if (settled) return;
      settled = true;
      const ok = status === "done";
      const error = ok ? undefined : (err as string | null | undefined) ?? undefined;
      const state: OpRunState = { sessionId, status: ok ? "done" : "failed", error };
      setRunState((s) => (s[op.id]?.sessionId === sessionId ? { ...s, [op.id]: state } : s));
      setOpenRun({ op, state });
      runSubs.current[op.id]?.();
      delete runSubs.current[op.id];
    };
    const close = subscribeSession(sessionId, (kind, data) => {
      if (kind === "op_done") settle(data.status, data.error);
    });
    // O canal SSE não tem replay: uma falha rápida pode publicar op_done antes
    // da assinatura conectar e o chip ficaria "rodando" para sempre. Confere o
    // histórico persistido algumas vezes como rede de segurança.
    const catchUp = async () => {
      if (settled) return;
      try {
        const history = await fetchRunHistory(folder);
        const run = history.runs.find((r) => r.session_id === sessionId);
        if (run && (run.status === "done" || run.status === "failed")) settle(run.status, run.error);
      } catch {
        /* histórico é opcional */
      }
    };
    timers.push(setTimeout(() => void catchUp(), 1500), setTimeout(() => void catchUp(), 6000));
    runSubs.current[op.id] = () => {
      close();
      timers.forEach(clearTimeout);
    };
  }, [folder]);

  const handleRunOperation = useCallback(async (op: DashboardOperation) => {
    if (op.kind === "chat") {
      if (op.preview) {
        try {
          const { session_id } = await planOperation(folder, op.id);
          setPlanReview({ op, sessionId: session_id });
        } catch (e) {
          toast(t("apps.ops.planFailed", { error: errMsg(e) }), "error");
        }
        return;
      }
      try {
        const result = await runOperation(folder, op.id);
        trackChatOpSession(op, result.session_id);
      } catch (e) {
        toast(t("apps.ops.startFailed", { error: errMsg(e) }), "error");
        setRunState((s) => {
          const { [op.id]: _gone, ...rest } = s;
          void _gone;
          return rest;
        });
      }
      return;
    }
    if (!op.table) {
      toast(t("apps.ops.noTarget"), "error");
      return;
    }
    try {
      const tbl = await getVaultDataTable(op.table);
      onFormOp(op, tbl);
    } catch (e) {
      toast(t("apps.ops.loadTargetFailed", { error: errMsg(e) }), "error");
    }
  }, [folder, trackChatOpSession, onFormOp]);

  const handleApprovePlan = useCallback(async (op: DashboardOperation, approvedPlan: string) => {
    setPlanReview(null);
    try {
      const result = await executeOperation(folder, op.id, approvedPlan);
      trackChatOpSession(op, result.session_id);
    } catch (e) {
      toast(t("apps.ops.approvedFailed", { error: errMsg(e) }), "error");
    }
  }, [folder, trackChatOpSession]);

  const handleOpenRun = useCallback((op: DashboardOperation) => {
    const state = runState[op.id];
    if (state) setOpenRun({ op, state });
  }, [runState]);

  const handleAddOperation = useCallback(async (op: DashboardOperation) => {
    try {
      const next = await addOperation(folder, op);
      setDashboard(next);
      setShowAddOp(false);
      toast(t("apps.ops.added", { label: op.label }), "success");
    } catch (e) {
      toast(t("apps.ops.addFailed", { error: errMsg(e) }), "error");
    }
  }, [folder, setDashboard]);

  const handleRemoveOperation = useCallback(async (opId: string) => {
    try {
      setDashboard(await deleteOperation(folder, opId));
    } catch (e) {
      toast(t("apps.ops.removeFailed", { error: errMsg(e) }), "error");
    }
  }, [folder, setDashboard]);

  return {
    runState, setRunState, openRun, setOpenRun, pendingRemoval, setPendingRemoval,
    planReview, setPlanReview, showAddOp, setShowAddOp, showOpWizard, setShowOpWizard,
    handleRunOperation, handleApprovePlan, handleOpenRun, handleAddOperation, handleRemoveOperation,
  };
}
