import { useState } from "react";
import { Check, ChevronRight, Loader2, Wrench, X } from "lucide-react";
import type { ToolStep } from "./chatUtils";

function fmtDuration(ms?: number): string {
  if (ms === undefined) return "";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1).replace(".", ",")} s`;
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

/** Linha do tempo compacta das ferramentas usadas na resposta. */
export function ToolTimeline({ steps }: { steps: ToolStep[] }) {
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
          {steps.length} {steps.length === 1 ? "ferramenta" : "ferramentas"}
          {!running && total > 0 && ` · ${fmtDuration(total)}`}
          {failed > 0 && ` · ${failed} com erro`}
        </span>
      </button>
      {expanded && (
        <ol className="tool-steps">
          {steps.map((s) => (
            <li key={s.id} className={`tool-step ${s.status}`}>
              <button className="tool-step-row" onClick={() => toggle(s.id)}>
                <StepIcon status={s.status} />
                <span className="tool-name">{s.name}</span>
                <span className="tool-dur">{s.status === "running" ? "rodando…" : fmtDuration(s.durationMs)}</span>
              </button>
              {detail.has(s.id) && (
                <div className="tool-detail">
                  {s.args !== undefined && <><span className="t-label-caps">Entrada</span><pre>{pretty(s.args)}</pre></>}
                  {s.result !== undefined && <><span className="t-label-caps">Resultado</span><pre>{pretty(s.result)}</pre></>}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
