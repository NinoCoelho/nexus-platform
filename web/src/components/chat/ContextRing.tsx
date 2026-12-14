/** Anel de ocupação do contexto, ao lado do seletor de modelo.
 *
 * Enche com a fração estimada do contexto da sessão e muda de cor por zona
 * (sálvia → ocre → vermelhão). Quando o backend compacta, `compactedAt`
 * muda: o anel faz a animação de "esvaziar" e o cartão de hover passa a
 * dizer quando foi. Fonte dos números: GET /api/sessions/{id}/usage e o
 * evento SSE `context` (mesmo cálculo no core). */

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
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(".", ",")}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1).replace(".", ",")}k`;
  return String(n);
}

export function ContextRing({
  snap,
  compactedAt,
}: {
  snap: ContextSnapshot | null;
  compactedAt: Date | null;
}) {
  const pct = Math.max(0, Math.min(100, snap?.pct ?? 0));
  const zone = snap ? zoneOf(snap) : "ok";
  const label = snap
    ? `Contexto: ${Math.round(pct)}% usado (${fmt(snap.used)} de ${fmt(snap.window)} tokens)`
    : "Contexto: ainda vazio";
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
        <strong>{snap ? `${Math.round(pct)}% do contexto` : "Contexto vazio"}</strong>
        {snap && (
          <span className="num">
            {fmt(snap.used)} de {fmt(snap.window)} tokens
          </span>
        )}
        <span className="muted">
          Perto do limite, a conversa é resumida sozinha — o assistente ainda
          consegue buscar o que foi resumido.
        </span>
        {compactedAt && (
          <span className="ctx-card-compacted">
            Resumida às{" "}
            {compactedAt.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}
          </span>
        )}
      </span>
    </span>
  );
}
