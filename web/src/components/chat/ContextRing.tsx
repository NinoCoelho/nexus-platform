// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Anel de ocupação do contexto, ao lado do seletor de modelo.
 *
 * Enche com a fração estimada do contexto da sessão e muda de cor por zona
 * (sálvia → ocre → vermelhão). Quando o backend compacta, `compactedAt`
 * muda: o anel faz a animação de "esvaziar" e o cartão de hover passa a
 * dizer quando foi. Fonte dos números: GET /api/sessions/{id}/usage e o
 * evento SSE `context` (mesmo cálculo no core). */

import { fmtNumber, fmtTime, useT } from "../../i18n";

export type ContextSnapshot = {
  used: number; // tokens estimados no contexto
  window: number; // janela efetiva do modelo
  pct: number; // 0–100
  zone?: string; // rótulo do core (green/yellow/orange/red…), opcional
};

const R = 9;
const C = 2 * Math.PI * R;

function zoneOf(snap: ContextSnapshot): "ok" | "warn" | "hot" {
  const z = (snap.zone || "").toLowerCase();
  if (z === "red" || z === "critical" || z === "hot") return "hot";
  if (z === "yellow" || z === "orange" || z === "warn" || z === "warning") return "warn";
  if (z === "green" || z === "ok") return "ok";
  if (snap.pct >= 85) return "hot";
  if (snap.pct >= 60) return "warn";
  return "ok";
}

function fmt(n: number): string {
  const dig = (d: number) => ({ minimumFractionDigits: d, maximumFractionDigits: d });
  if (n >= 1_000_000) return `${fmtNumber(n / 1_000_000, dig(1))}M`;
  if (n >= 1000) return `${fmtNumber(n / 1000, dig(n >= 10_000 ? 0 : 1))}k`;
  return String(n);
}

export function ContextRing({
  snap,
  compactedAt,
}: {
  snap: ContextSnapshot | null;
  compactedAt: Date | null;
}) {
  const { t } = useT();
  const pct = Math.max(0, Math.min(100, snap?.pct ?? 0));
  const zone = snap ? zoneOf(snap) : "ok";
  const label = snap
    ? t("chat.ctx.aria", { pct: Math.round(pct), used: fmt(snap.used), window: fmt(snap.window) })
    : t("chat.ctx.ariaEmpty");
  return (
    <span className={`ctx-ring zone-${zone}`} tabIndex={0} aria-label={label} role="img">
      <svg
        key={compactedAt?.getTime() ?? 0}
        className={compactedAt ? "drained" : undefined}
        width="24"
        height="24"
        viewBox="0 0 24 24"
        aria-hidden
      >
        <circle className="ctx-track" cx="12" cy="12" r={R} />
        <circle
          className="ctx-fill"
          cx="12"
          cy="12"
          r={R}
          strokeDasharray={C}
          strokeDashoffset={C * (1 - pct / 100)}
          transform="rotate(-90 12 12)"
        />
      </svg>
      <span className="ctx-card" role="tooltip">
        <strong>{snap ? t("chat.ctx.title", { pct: Math.round(pct) }) : t("chat.ctx.titleEmpty")}</strong>
        {snap && (
          <span className="num">
            {t("chat.ctx.tokens", { used: fmt(snap.used), window: fmt(snap.window) })}
          </span>
        )}
        <span className="muted">
          {t("chat.ctx.note")}
        </span>
        {compactedAt && (
          <span className="ctx-card-compacted">
            {t("chat.ctx.compactedAt", { time: fmtTime(compactedAt, { hour: "2-digit", minute: "2-digit" }) })}
          </span>
        )}
      </span>
    </span>
  );
}
