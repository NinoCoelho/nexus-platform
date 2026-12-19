// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { Pencil, Users } from "lucide-react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import type { BotItem } from "../chat/bots";
import { TeamDialog } from "./TeamDialog";
import { continueTeam, type TeamInfo } from "./botsApi";
import "./bots.css";

/**
 * Faixa de identidade do time no cabeçalho do chat: nome, @handle de cada
 * membro (líder primeiro), modo de resposta e editar. Não renderiza nada
 * quando a sessão não é um time. Busca o time em `GET /sessions/{id}`.
 */
export function TeamChips({ sessionId, bots, refreshKey = 0, onTeam }: {
  sessionId: string | null;
  /** Informa o time da sessão aberta (null se não for chat de time). */
  onTeam?: (team: TeamInfo | null) => void;
  bots: BotItem[];
  /** Mude para recarregar (ex.: fim de turno). */
  refreshKey?: number;
}) {
  const { t } = useT();
  const [team, setTeam] = useState<TeamInfo | null>(null);
  const [editing, setEditing] = useState(false);
  const [cascadeMsg, setCascadeMsg] = useState("");

  useEffect(() => { onTeam?.(team); }, [team]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onTeam?.(null), []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    setTeam(null);
    if (!sessionId) return;
    let alive = true;
    api<{ team?: TeamInfo | null }>("GET", `/api/sessions/${encodeURIComponent(sessionId)}`)
      .then((s) => { if (alive) setTeam(s.team ?? null); })
      .catch(() => { /* sem time: nada a mostrar */ });
    return () => { alive = false; };
  }, [sessionId, refreshKey]);

  const more = useCallback(async () => {
    if (!sessionId) return;
    try {
      const r = await continueTeam(sessionId);
      setCascadeMsg(r.continued ? t("skills.bots.chips.moreDone") : t("skills.bots.chips.moreNone"));
    } catch (e) {
      setCascadeMsg(errorMessage(e));
    }
  }, [sessionId, t]);

  if (!team || !sessionId) return null;
  const byId = new Map(bots.map((b) => [b.id, b]));
  return (
    <>
      <div className="team-chips" role="group" aria-label={t("skills.bots.chips.aria", { name: team.name })}>
        <Users size={14} aria-hidden />
        <span className="team-chips-name">{team.name}</span>
        {team.members.map((id, i) => {
          const b = byId.get(id);
          if (!b) return null;
          return (
            <span key={id} className="team-chip" title={i === 0 ? t("skills.bots.chips.leadTitle") : b.name}>
              <span className="team-dot" style={{ background: b.color || "var(--accent)" }} />
              @{b.handle}{i === 0 && <span className="team-lead-tag">{t("skills.bots.chips.lead")}</span>}
            </span>
          );
        })}
        <span className="muted team-chips-mode">{team.mode === "round" ? t("skills.bots.chips.modeRound") : t("skills.bots.chips.modeLead")}</span>
        <button className="icon-btn team-more-btn" title={t("skills.bots.chips.moreTitle")} onClick={() => void more()}>{t("skills.bots.chips.more")}</button>
        <button className="icon-btn" title={t("skills.bots.chips.edit")} aria-label={t("skills.bots.chips.edit")} onClick={() => setEditing(true)}>
          <Pencil size={13} />
        </button>
        {cascadeMsg && <span className="muted team-chips-mode">{cascadeMsg}</span>}
      </div>
      <TeamDialog
        open={editing}
        bots={bots}
        edit={{ sessionId, team }}
        onClose={() => setEditing(false)}
        onUpdated={setTeam}
      />
    </>
  );
}
