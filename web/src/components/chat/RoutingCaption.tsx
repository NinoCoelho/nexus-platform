// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Legenda quieta sob a última resposta do assistente: modelo, origem da
// escolha, raciocínio efetivo, custo estimado, tentativas — e o menu
// "tentar de novo ▾" (retry-with). Só existe quando o `done` trouxe `routing`.

import { useEffect, useRef, useState } from "react";
import { ChevronDown, TrendingUp } from "lucide-react";
import { formatUsd, reasoningWord, sourceHint, sourceLabel, type RetryOptions, type RoutingMeta } from "../../apiRouting";
import { useT } from "../../i18n";
import "../../styles/models.css";

export function RoutingCaption({
  routing,
  canRetry,
  onRetry,
}: {
  routing: RoutingMeta;
  canRetry: boolean;
  onRetry: (o: RetryOptions) => void;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const parts: string[] = [routing.model];
  if (routing.source) parts.push(sourceLabel(routing.source));
  const word = reasoningWord(routing.reasoning_effective);
  if (word) parts.push(t("chat.routing.reasoning", { word }));
  if (routing.cost_estimate_usd != null) parts.push(formatUsd(routing.cost_estimate_usd, true));
  if ((routing.attempts ?? 0) > 1) parts.push(t("chat.routing.attempts", { n: routing.attempts ?? 0 }));

  const pick = (o: RetryOptions) => { setOpen(false); onRetry(o); };

  return (
    <div className="routing-caption">
      <span
        title={
          [
            routing.upstream_model ? t("chat.routing.upstream", { model: routing.upstream_model }) : "",
            routing.source ? sourceHint(routing.source) : "",
          ].filter(Boolean).join("\n") || undefined
        }
      >
        {parts.join(" · ")}
      </span>
      {routing.escalated && (
        <span className="routing-escalated" title={t("chat.routing.escalatedTitle")}>
          <TrendingUp size={11} aria-hidden /> {t("chat.routing.escalated")}
        </span>
      )}
      {canRetry && (
        <span className="routing-retry" ref={ref}>
          <button
            type="button"
            className="routing-retry-btn"
            aria-haspopup="menu"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {t("chat.routing.retry")} <ChevronDown size={11} aria-hidden />
          </button>
          {open && (
            <div className="menu routing-retry-menu" role="menu">
              <button type="button" role="menuitem" className="menu-item" onClick={() => pick({ reasoning: "higher" })}>
                {t("chat.routing.moreReasoning")}
              </button>
              <button type="button" role="menuitem" className="menu-item" onClick={() => pick({ routing: "performance" })}>
                {t("chat.routing.performance")}
              </button>
            </div>
          )}
        </span>
      )}
    </div>
  );
}
