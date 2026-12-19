// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { createContext, useContext, useState } from "react";
import { Check, ChevronRight, Circle, FileText, Minus, RotateCw, X } from "lucide-react";
import { Button } from "../Button";
import { useOpenInVault } from "./VaultLink";
import { planProgress, type PlanPhase, type PlanResult, type PlanStepStatus } from "./planModel";
import { errorMessage, useT } from "../../i18n";

/** Ações do cartão providas pela tela do chat (executar = approve + um turno
 * `mode=execute`; cancelar = abandona o plano). */
export const PlanActionsContext = createContext<{
  approve?: (path: string) => Promise<void>;
  cancel?: (path: string) => Promise<void>;
  /** Retoma um plano parado (approved/executing) com um turno mode=execute. */
  resume?: (path: string) => Promise<void>;
  /** Há um turno do agente em andamento. */
  busy?: boolean;
  /** Assinatura (JSON) do plano mais recente da conversa: só ele oferece "Retomar". */
  latestPlanKey?: string | null;
}>({});

const STATUS_KEYS = ["draft", "approved", "executing", "done", "abandoned"];

function StepMark({ status, active }: { status: PlanStepStatus; active?: boolean }) {
  if (active) return <span className="plan-step-ring" aria-hidden="true" />;
  if (status === "done") return <Check size={13} />;
  if (status === "failed") return <X size={13} />;
  if (status === "skipped") return <Minus size={13} />;
  return <Circle size={11} />;
}

function Phase({ phase, index, current, defaultOpen, activeId }: {
  phase: PlanPhase; index: number; current: boolean; defaultOpen: boolean; activeId: string | null;
}) {
  const { t } = useT();
  const [open, setOpen] = useState<boolean | null>(null);
  const expanded = open ?? defaultOpen;
  const done = phase.steps.filter((s) => s.status === "done" || s.status === "skipped").length;
  return (
    <li className={`plan-phase${current ? " current" : ""}`}>
      <button className="plan-phase-head" onClick={() => setOpen(!expanded)} aria-expanded={expanded}>
        <ChevronRight size={13} className={expanded ? "rot" : ""} />
        <span className="plan-phase-name">{index + 1}. {phase.name}</span>
        <span className={`plan-gate ${phase.gate}`}>{t(`chat.plan.gate.${phase.gate}`)}</span>
        <span className="plan-phase-count">{done}/{phase.steps.length}</span>
      </button>
      {expanded && (
        <div className="plan-phase-body">
          <ul className="plan-steps">
            {phase.steps.map((s) => (
              <li key={s.id} className={`plan-step ${s.status}${s.id === activeId ? " active" : ""}`}>
                <span className="plan-step-mark" title={t(s.id === activeId ? "chat.plan.step.running" : `chat.plan.step.${s.status}`)}>
                  <StepMark status={s.status} active={s.id === activeId} />
                </span>
                <span className="plan-step-text">{s.text}</span>
                {s.note && <span className="plan-step-note">{s.note}</span>}
              </li>
            ))}
          </ul>
          {phase.exit_check && (
            <p className="plan-exit"><span className="t-label-caps">{t("chat.plan.exitCheck")}</span> {phase.exit_check}</p>
          )}
        </div>
      )}
    </li>
  );
}

/** Cartão do plano: estado vivo a partir do último resultado da tool `plan`. */
export function PlanCard({ result }: { result: PlanResult }) {
  const { t } = useT();
  const { approve, cancel, resume, busy: chatBusy, latestPlanKey } = useContext(PlanActionsContext);
  const openInVault = useOpenInVault();
  const [busy, setBusy] = useState<"" | "approve" | "cancel">("");
  // Fica true depois de um clique bem-sucedido: o cartão só vira "executing"
  // quando o agente marca o primeiro passo, e até lá o botão não pode voltar.
  const [approved, setApproved] = useState(false);
  // Cancelado com sucesso: o cartão mostra "abandoned" sem esperar o agente.
  const [cancelled, setCancelled] = useState(false);
  const [err, setErr] = useState("");
  const { plan, path } = result;
  const { done, total } = planProgress(plan);

  const run = async (kind: "approve" | "cancel", fn: ((p: string) => Promise<void>) | undefined, ok: () => void) => {
    if (!fn || busy) return;
    setBusy(kind);
    setErr("");
    try {
      await fn(path);
      ok();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy("");
    }
  };
  const onApprove = () => run("approve", approve, () => setApproved(true));
  const onCancel = () => run("cancel", cancel, () => setCancelled(true));
  const onResume = () => run("approve", resume, () => setApproved(true));
  const status = cancelled ? "abandoned" : plan.status;
  const stoppable = plan.status === "approved" || plan.status === "executing";
  const isLatest = latestPlanKey == null || latestPlanKey === JSON.stringify(plan);
  const canResume = stoppable && !chatBusy && !cancelled && isLatest && !!resume;
  // Passo em execução: o primeiro aberto (da fase atual, senão de qualquer fase)
  // enquanto o agente trabalha neste plano.
  const running = stoppable && !!chatBusy && isLatest && !cancelled;
  const openIn = (ph?: PlanPhase) => ph?.steps.find((x) => x.status === "open")?.id ?? null;
  const activeId = running
    ? openIn(plan.phases[plan.current_phase - 1]) ?? plan.phases.map((ph) => openIn(ph)).find(Boolean) ?? null
    : null;

  return (
    <div className="plan-card">
      <div className="plan-head">
        <span className="plan-title">{plan.title}</span>
        <span className={`plan-status ${status}`}>{STATUS_KEYS.includes(status) ? t(`chat.plan.status.${status as "draft"}`) : status}</span>
      </div>
      <div className="plan-progress">{t("chat.plan.progress", { done, total })}</div>
      <ol className="plan-phases">
        {plan.phases.map((ph, i) => (
          <Phase
            key={i}
            phase={ph}
            index={i}
            current={i + 1 === plan.current_phase}
            defaultOpen={plan.status === "draft" || i + 1 === plan.current_phase}
            activeId={activeId}
          />
        ))}
      </ol>
      {(plan.status === "draft" || canResume || openInVault) && path && (
        <div className="plan-actions">
          {plan.status === "draft" && approve && (
            <Button variant="primary" size="compact" loading={busy === "approve"}
              disabled={approved || cancelled || busy === "cancel"} onClick={onApprove}>
              {t("chat.plan.approve")}
            </Button>
          )}
          {canResume && (
            <Button variant="primary" size="compact" loading={busy === "approve"} onClick={onResume}>
              <RotateCw size={13} aria-hidden="true" /> {t("chat.plan.resume")}
            </Button>
          )}
          {plan.status === "draft" && cancel && (
            <Button variant="ghost" size="compact" loading={busy === "cancel"}
              disabled={cancelled || approved || busy === "approve"} onClick={onCancel}>
              {t("chat.plan.cancel")}
            </Button>
          )}
          {openInVault && (
            <Button variant="ghost" size="compact" onClick={() => openInVault(path)}>
              <FileText size={13} aria-hidden="true" /> {t("chat.plan.openVault")}
            </Button>
          )}
        </div>
      )}
      {err && <p className="plan-error" role="alert">{err}</p>}
    </div>
  );
}
