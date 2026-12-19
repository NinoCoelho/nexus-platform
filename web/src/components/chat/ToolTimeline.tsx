// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Loader2, Wrench, X } from "lucide-react";
import type { ToolStep } from "./chatUtils";
import { previewOf } from "./toolProgress";
import { PlanCard } from "./PlanCard";
import { latestPlan } from "./planModel";
import { fmtNumber, useT } from "../../i18n";

function fmtDuration(ms?: number): string {
  if (ms === undefined) return "";
  if (ms < 1000) return `${ms} ms`;
  return `${fmtNumber(ms / 1000, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
}

function pretty(v: unknown, max = 1500): string {
  if (v === undefined || v === null) return "";
  let s = typeof v === "string" ? v : JSON.stringify(v, null, 2);
  if (s.length > max) s = s.slice(0, max) + "\n…";
  return s;
}

function StepIcon({ status }: { status: ToolStep["status"] }) {
  if (status === "running") return <Loader2 size={13} className="spin" />;
  if (status === "error") return <X size={13} />;
  return <Check size={13} />;
}

/** Saída parcial de um comando em execução: monoespaçada, rolagem própria,
 * segue o fim enquanto cresce; recolhida mostra só a cauda ("ver tudo" expande). */
function LiveOutput({ progress }: { progress: NonNullable<ToolStep["progress"]> }) {
  const { t } = useT();
  const [all, setAll] = useState(false);
  const ref = useRef<HTMLPreElement>(null);
  const preview = previewOf(progress);
  const shown = all ? progress.text : preview.text;
  const hidden = all ? progress.dropped : preview.hidden;
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [shown]);
  return (
    <div className="tool-live" aria-live="off">
      <pre ref={ref} className={`tool-live-out${all ? " all" : ""}`} tabIndex={0}>{shown}</pre>
      {(hidden > 0 || (!all && progress.text.length > preview.text.length)) && (
        <button className="tool-live-more" onClick={() => setAll(!all)}>
          {all
            ? t("chat.tools.showEnd")
            : t("chat.tools.showAll", { count: fmtNumber(hidden) })}
        </button>
      )}
    </div>
  );
}

/** Cartão do plano (último resultado da tool `plan` = estado atual), ou nada. */
export function LatestPlanCard({ steps }: { steps: ToolStep[] }) {
  const plan = latestPlan(steps);
  return plan ? <PlanCard result={plan} /> : null;
}

/**
 * Linha do tempo compacta das ferramentas usadas na resposta. `plan` vira um
 * cartão; só cai na linha do tempo se o resultado não puder ser lido (ou ainda
 * estiver rodando). Com `planCard={false}` o cartão não é desenhado aqui: quem
 * chama o coloca abaixo do texto da resposta (`LatestPlanCard`), onde o usuário
 * o vê e pode aprovar.
 */
export function ToolTimeline({ steps: all, planCard = true }: { steps: ToolStep[]; planCard?: boolean }) {
  const plan = latestPlan(all);
  const steps = plan ? all.filter((s) => s.name !== "plan" || latestPlan([s]) === null) : all;
  return (
    <>
      {steps.length > 0 && <ToolList steps={steps} />}
      {planCard && plan && <PlanCard result={plan} />}
    </>
  );
}

function ToolList({ steps }: { steps: ToolStep[] }) {
  const { t } = useT();
  const running = steps.some((s) => s.status === "running");
  const [open, setOpen] = useState<boolean | null>(null);
  const [detail, setDetail] = useState<Set<string>>(new Set());
  const expanded = open ?? running;
  const total = steps.reduce((n, s) => n + (s.durationMs ?? 0), 0);
  const failed = steps.filter((s) => s.status === "error").length;

  const toggle = (id: string) =>
    setDetail((d) => {
      const n = new Set(d);
      if (n.has(id)) n.delete(id); else n.add(id);
      return n;
    });

  return (
    <div className="tool-timeline">
      <button className="tool-timeline-head" onClick={() => setOpen(!expanded)} aria-expanded={expanded}>
        <ChevronRight size={13} className={expanded ? "rot" : ""} />
        <Wrench size={13} />
        <span>
          {t("chat.tools.count", { n: steps.length })}
          {!running && total > 0 && ` · ${fmtDuration(total)}`}
          {failed > 0 && ` · ${t("chat.tools.failed", { n: failed })}`}
        </span>
      </button>
      {expanded && (
        <ol className="tool-steps">
          {steps.map((s) => (
            <li key={s.id} className={`tool-step ${s.status}`}>
              <button className="tool-step-row" onClick={() => toggle(s.id)}>
                <StepIcon status={s.status} />
                <span className="tool-name">{s.name}</span>
                <span className="tool-dur">{s.status === "running" ? t("chat.tools.running") : fmtDuration(s.durationMs)}</span>
              </button>
              {s.status === "running" && s.progress && <LiveOutput progress={s.progress} />}
              {detail.has(s.id) && (
                <div className="tool-detail">
                  {s.args !== undefined && <><span className="t-label-caps">{t("chat.tools.input")}</span><pre>{pretty(s.args)}</pre></>}
                  {s.result !== undefined && <><span className="t-label-caps">{t("chat.tools.result")}</span><pre>{pretty(s.result)}</pre></>}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
