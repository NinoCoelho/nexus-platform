// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Atalhos do dashboard: cada chip é uma operação definida em `_data.md`.
 * Chip "chat" dispara uma sessão oculta do agente; o chip mostra o estado da
 * última execução (girando, ok, falha clicável). Chip "form" abre um
 * formulário de nova linha da tabela alvo.
 */
import type { ReactNode } from "react";
import { AlertTriangle, Check, FileText, MessageSquare, Sparkles, X } from "lucide-react";
import type { DashboardOperation } from "../../api/dashboard";
import { useT } from "../../../../i18n";

export type OpRunStatus = "running" | "done" | "failed";

export interface OpRunState {
  sessionId: string;
  status: OpRunStatus;
  error?: string;
}

interface Props {
  operations: DashboardOperation[];
  runState?: Record<string, OpRunState>;
  onRunOperation: (op: DashboardOperation) => void;
  onOpenRun?: (op: DashboardOperation) => void;
  onAddOperation: () => void;
  onAddOperationWizard?: () => void;
  onRemoveOperation?: (opId: string) => void;
}

function indicatorTitle(state: OpRunState | undefined, t: ReturnType<typeof useT>["t"]): string {
  if (!state) return "";
  if (state.status === "running") return t("apps.ops.running");
  if (state.status === "failed") {
    return state.error ? t("apps.ops.lastFailedWith", { error: state.error }) : t("apps.ops.lastFailed");
  }
  return t("apps.ops.lastDone");
}

function renderIndicator(status: OpRunStatus): ReactNode {
  if (status === "running") return <span className="ad-spin" aria-hidden />;
  if (status === "failed") return <AlertTriangle size={14} aria-hidden />;
  return <Check size={14} aria-hidden />;
}

export default function OperationChips({
  operations,
  runState,
  onRunOperation,
  onOpenRun,
  onAddOperation,
  onAddOperationWizard,
  onRemoveOperation,
}: Props) {
  const { t } = useT();
  return (
    <div className="ad-chips">
      {operations.map((op) => {
        const state = runState?.[op.id];
        const title = indicatorTitle(state, t);
        return (
          <div key={op.id} className={`ad-chip ad-chip-${op.kind}`}>
            <button
              type="button"
              className="ad-chip-btn"
              onClick={() => onRunOperation(op)}
              title={op.prompt || op.label}
              disabled={state?.status === "running"}
            >
              {op.kind === "form" ? <FileText size={14} /> : <MessageSquare size={14} />}
              <span>{op.label}</span>
            </button>
            {state && onOpenRun && (
              <button
                type="button"
                className={`ad-chip-status ad-chip-status-${state.status}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenRun(op);
                }}
                title={title}
                aria-label={title}
              >
                {renderIndicator(state.status)}
              </button>
            )}
            {onRemoveOperation && (
              <button
                type="button"
                className="ad-chip-remove"
                onClick={(e) => {
                  e.stopPropagation();
                  onRemoveOperation(op.id);
                }}
                title={t("apps.ops.remove")}
                aria-label={t("apps.ops.remove")}
              >
                <X size={13} />
              </button>
            )}
          </div>
        );
      })}
      <button type="button" className="ad-chip ad-chip-add" onClick={onAddOperation} title={t("apps.ops.addTitle")}>
        {t("apps.ops.addAction")}
      </button>
      {onAddOperationWizard && (
        <button
          type="button"
          className="ad-chip ad-chip-add"
          onClick={onAddOperationWizard}
          title={t("apps.ops.wizardTitle")}
        >
          <Sparkles size={14} /> {t("apps.ops.wizard")}
        </button>
      )}
    </div>
  );
}
