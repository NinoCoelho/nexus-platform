import { useCallback, useEffect, useState } from "react";
import { Pencil, Users } from "lucide-react";
import { api } from "../../api";
import type { BotItem } from "../chat/bots";
import { TeamDialog } from "./TeamDialog";
import { continueTeam, type TeamInfo } from "./botsApi";
import "./bots.css";

/**
 * Faixa de identidade do time no cabeçalho do chat: nome, @handle de cada
 * membro (líder primeiro), modo de resposta e editar. Não renderiza nada
 * quando a sessão não é um time. Busca o time em `GET /sessions/{id}`.
 */
export function TeamChips({ sessionId, bots, refreshKey = 0 }: {
  sessionId: string | null;
  bots: BotItem[];
  /** Mude para recarregar (ex.: fim de turno). */
  refreshKey?: number;
}) {
  const [team, setTeam] = useState<TeamInfo | null>(null);
  const [editing, setEditing] = useState(false);
  const [cascadeMsg, setCascadeMsg] = useState("");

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
      setCascadeMsg(r.continued ? "Mais rodadas liberadas." : "Nada a continuar.");
    } catch (e) {
      setCascadeMsg(String(e));
    }
  }, [sessionId]);

  if (!team || !sessionId) return null;
  const byId = new Map(bots.map((b) => [b.id, b]));
  return (
    <>
      <div className="team-chips" role="group" aria-label={`Time ${team.name}`}>
        <Users size={14} aria-hidden />
        <span className="team-chips-name">{team.name}</span>
        {team.members.map((id, i) => {
          const b = byId.get(id);
          if (!b) return null;
          return (
            <span key={id} className="team-chip" title={i === 0 ? "Líder — responde quando ninguém é mencionado" : b.name}>
              <span className="team-dot" style={{ background: b.color || "var(--accent)" }} />
              @{b.handle}{i === 0 && <span className="team-lead-tag">líder</span>}
            </span>
          );
        })}
        <span className="muted team-chips-mode">{team.mode === "round" ? "todos respondem" : "líder responde"}</span>
        <button className="icon-btn" title="Liberar mais rodadas da conversa entre bots" onClick={() => void more()}>+ rodadas</button>
        <button className="icon-btn" title="Editar time" aria-label="Editar time" onClick={() => setEditing(true)}>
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
