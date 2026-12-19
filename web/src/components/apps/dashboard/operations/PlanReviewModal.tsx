// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Revisão do plano do agente antes de executar uma ação com `preview: true`.
 * Espera o turno de planejamento terminar (`op_done`), lê a última resposta do
 * assistente e extrai o bloco `nexus-plan`. O JSON pode ser editado: a
 * execução usa o texto aprovado, não a saída original do agente.
 */
import { useCallback, useEffect, useState } from "react";
import type { DashboardOperation } from "../../api/dashboard";
import { Button } from "../../../Button";
import { Textarea } from "../../../Input";
import { Dialog } from "../../../ui";
import { getSession, subscribeSession } from "../session";
import { useT, errorMessage } from "../../../../i18n";

interface PlanStep {
  action: string;
  target?: string;
  detail?: string;
  mutates?: boolean;
}

interface Props {
  operation: DashboardOperation;
  sessionId: string;
  onApprove: (approvedPlan: string) => void | Promise<void>;
  onCancel: () => void;
}

function extractPlanFence(text: string): { json: string } | null {
  const re = /```nexus-plan\s*\n([\s\S]*?)```/g;
  let last: RegExpExecArray | null = null;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) last = m;
  return last ? { json: last[1].trim() } : null;
}

function parseSteps(json: string): PlanStep[] | null {
  try {
    const parsed = JSON.parse(json);
    if (!Array.isArray(parsed)) return null;
    return parsed.map((s) => ({
      action: typeof s.action === "string" ? s.action : "(desconhecido)",
      target: typeof s.target === "string" ? s.target : undefined,
      detail: typeof s.detail === "string" ? s.detail : undefined,
      mutates: !!s.mutates,
    }));
  } catch {
    return null;
  }
}

export default function PlanReviewModal({ operation, sessionId, onApprove, onCancel }: Props) {
  const { t } = useT();
  const [planText, setPlanText] = useState<string | null>(null);
  const [editedPlan, setEditedPlan] = useState("");
  const [prose, setProse] = useState("");
  const [status, setStatus] = useState<"running" | "ready" | "failed">("running");
  const [error, setError] = useState<string | null>(null);
  const [committing, setCommitting] = useState(false);

  useEffect(() => {
    let cancelled = false;

    const finish = async () => {
      try {
        const detail = await getSession(sessionId);
        if (cancelled) return;
        const lastAssistant = [...detail.messages].reverse().find((m) => m.role === "assistant");
        const content = lastAssistant?.content ?? "";
        const fence = extractPlanFence(content);
        if (!fence) {
          setStatus("failed");
          setError(t("apps.plan.unreadable"));
          setProse(content);
          return;
        }
        setPlanText(fence.json);
        setEditedPlan(fence.json);
        setProse(content.replace(/```nexus-plan[\s\S]*?```/g, "").trim());
        setStatus("ready");
      } catch (e) {
        if (cancelled) return;
        setStatus("failed");
        setError(errorMessage(e));
      }
    };

    let done = false;
    const close = subscribeSession(sessionId, (kind, data) => {
      if (kind !== "op_done" || done) return;
      done = true;
      if (data.status !== "done") {
        setStatus("failed");
        setError((data.error as string | undefined) ?? t("apps.plan.failed"));
        return;
      }
      void finish();
    });
    // Sem replay no SSE: se o plano ficou pronto antes da assinatura conectar,
    // o op_done se perdeu. Confere a sessão algumas vezes; só conclui quando
    // já existe um plano legível (senão segue esperando o evento).
    const catchUp = async () => {
      if (done || cancelled) return;
      try {
        const detail = await getSession(sessionId);
        const last = [...detail.messages].reverse().find((m) => m.role === "assistant");
        if (!done && !cancelled && last && extractPlanFence(last.content ?? "")) {
          done = true;
          void finish();
        }
      } catch {
        /* sessão ainda nascendo */
      }
    };
    const timers = [setTimeout(() => void catchUp(), 2000), setTimeout(() => void catchUp(), 8000)];
    return () => {
      cancelled = true;
      timers.forEach(clearTimeout);
      close();
    };
  }, [sessionId]);

  const handleApprove = useCallback(async () => {
    if (committing || status !== "ready") return;
    setCommitting(true);
    try {
      await onApprove(editedPlan.trim() || planText || "[]");
    } finally {
      setCommitting(false);
    }
  }, [committing, status, editedPlan, planText, onApprove]);

  const steps = planText ? parseSteps(editedPlan || planText) : null;

  return (
    <Dialog
      open
      wide
      title={t("apps.plan.title", { label: operation.label })}
      onClose={onCancel}
      actions={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={committing}>{t("common.cancel")}</Button>
          <Button
            variant="primary"
            onClick={() => void handleApprove()}
            disabled={status !== "ready"}
            loading={committing}
            title={status === "ready" ? t("apps.plan.approveTitle") : t("apps.plan.waiting")}
          >
            {t("apps.plan.approve")}
          </Button>
        </>
      }
    >
      {status === "running" && (
        <p className="ad-hint">
          <span className="ad-spin" aria-hidden /> {t("apps.plan.building")}
        </p>
      )}

      {status === "failed" && (
        <div className="ad-error">
          {error ?? t("apps.plan.failed")}
          {prose && (
            <details>
              <summary>{t("apps.plan.showReply")}</summary>
              <pre className="ad-pre">{prose}</pre>
            </details>
          )}
        </div>
      )}

      {status === "ready" && (
        <>
          {prose && <p className="ad-prose">{prose}</p>}
          {steps && (
            <ol className="ad-plan-steps">
              {steps.map((step, i) => (
                <li key={i} className={`ad-plan-step${step.mutates ? " ad-plan-step-mutates" : ""}`}>
                  <span className="ad-plan-action">{step.action}</span>
                  {step.target && <span className="ad-plan-target">{step.target}</span>}
                  {step.mutates && <span className="ad-plan-tag" title={t("apps.plan.mutatesTitle")}>{t("apps.plan.mutates")}</span>}
                  {step.detail && <div className="ad-plan-detail">{step.detail}</div>}
                </li>
              ))}
            </ol>
          )}
          <details className="ad-plan-edit">
            <summary>{t("apps.plan.editJson")}</summary>
            <Textarea
              value={editedPlan}
              onChange={(e) => setEditedPlan(e.target.value)}
              rows={8}
              style={{ fontFamily: "var(--font-mono)", fontSize: 12 }}
            />
          </details>
        </>
      )}
    </Dialog>
  );
}
