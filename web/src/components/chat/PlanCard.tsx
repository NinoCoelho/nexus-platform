import { createContext, useContext, useState } from "react";
import { Check, ChevronRight, Circle, FileText, Minus, X } from "lucide-react";
import { Button } from "../Button";
import { useOpenInVault } from "./VaultLink";
import { planProgress, type PlanPhase, type PlanResult, type PlanStepStatus } from "./planModel";
import { errorMessage, useT } from "../../i18n";

/** Ações do cartão providas pela tela do chat (aprovar = POST + modo Execute + enviar). */
export const PlanActionsContext = createContext<{ approve?: (path: string) => Promise<void> }>({});

const STATUS_KEYS = ["draft", "approved", "executing", "done", "abandoned"];

function StepMark({ status }: { status: PlanStepStatus }) {
  if (status === "done") return <Check size={13} />;
  if (status === "failed") return <X size={13} />;
  if (status === "skipped") return <Minus size={13} />;
  return <Circle size={11} />;
}

function Phase({ phase, index, current, defaultOpen }: {
  phase: PlanPhase; index: number; current: boolean; defaultOpen: boolean;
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
              <li key={s.id} className={`plan-step ${s.status}`}>
                <span className="plan-step-mark" title={t(`chat.plan.step.${s.status}`)}><StepMark status={s.status} /></span>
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
  const { approve } = useContext(PlanActionsContext);
  const openInVault = useOpenInVault();
  const [busy, setBusy] = useState(false);
  // Fica true depois de um clique bem-sucedido: o cartão só vira "executing"
  // quando o agente marca o primeiro passo, e até lá o botão não pode voltar.
  const [approved, setApproved] = useState(false);
  const [err, setErr] = useState("");
  const { plan, path } = result;
  const { done, total } = planProgress(plan);

  const onApprove = async () => {
    if (!approve || busy || approved) return;
    setBusy(true);
    setErr("");
    try {
      await approve(path);
      setApproved(true);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="plan-card">
      <div className="plan-head">
        <span className="plan-title">{plan.title}</span>
        <span className={`plan-status ${plan.status}`}>{STATUS_KEYS.includes(plan.status) ? t(`chat.plan.status.${plan.status as "draft"}`) : plan.status}</span>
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
          />
        ))}
      </ol>
      {(plan.status === "draft" || openInVault) && path && (
        <div className="plan-actions">
          {plan.status === "draft" && approve && (
            <Button variant="primary" size="compact" loading={busy} disabled={approved} onClick={onApprove}>
              {t("chat.plan.approve")}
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
