/**
 * Atalhos do dashboard: cada chip é uma operação definida em `_data.md`.
 * Chip "chat" dispara uma sessão oculta do agente; o chip mostra o estado da
 * última execução (girando, ok, falha clicável). Chip "form" abre um
 * formulário de nova linha da tabela alvo.
 */
import type { ReactNode } from "react";
import { AlertTriangle, Check, FileText, MessageSquare, Sparkles, X } from "lucide-react";
import type { DashboardOperation } from "../../api/dashboard";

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

function indicatorTitle(state?: OpRunState): string {
  if (!state) return "";
  if (state.status === "running") return "Ação em andamento — clique para acompanhar";
  if (state.status === "failed") {
    return state.error ? `Última execução falhou: ${state.error}` : "Última execução falhou — clique para ver o que houve";
  }
  return "Última execução concluída — clique para ver";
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
  return (
    <div className="ad-chips">
      {operations.map((op) => {
        const state = runState?.[op.id];
        const title = indicatorTitle(state);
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
                title="Remover ação"
                aria-label="Remover ação"
              >
                <X size={13} />
              </button>
            )}
          </div>
        );
      })}
      <button type="button" className="ad-chip ad-chip-add" onClick={onAddOperation} title="Adicionar uma ação (formulário simples)">
        + Ação
      </button>
      {onAddOperationWizard && (
        <button
          type="button"
          className="ad-chip ad-chip-add"
          onClick={onAddOperationWizard}
          title="Projete uma ação com o assistente — descreva o que quer e o agente ajuda a montar."
        >
          <Sparkles size={14} /> Assistente
        </button>
      )}
    </div>
  );
}
