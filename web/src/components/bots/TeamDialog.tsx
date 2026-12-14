import { useEffect, useState } from "react";
import { Dialog } from "../ui";
import { toast } from "../ui";
import { Button } from "../Button";
import { Input } from "../Input";
import type { BotItem } from "../chat/bots";
import { createTeam, dissolveTeam, updateTeam, type TeamInfo, type TeamMode } from "./botsApi";
import "./bots.css";

type Props = {
  open: boolean;
  bots: BotItem[];
  onClose: () => void;
  /** Edição: sessão do time + estado atual. Ausente = criando. */
  edit?: { sessionId: string; team: TeamInfo } | null;
  /** Criado: abre o chat do time (sessão + bot líder). */
  onCreated?: (sessionId: string, leadId: string) => void;
  /** Editado ou desfeito (team = null). */
  onUpdated?: (team: TeamInfo | null) => void;
};

/** Cria/edita um time (chat em grupo): nome, membros (o primeiro é o líder) e modo de resposta. */
export function TeamDialog({ open, bots, onClose, edit, onCreated, onUpdated }: Props) {
  const [name, setName] = useState("");
  const [members, setMembers] = useState<string[]>([]);
  const [mode, setMode] = useState<TeamMode>("lead");
  const [busy, setBusy] = useState(false);
  const candidates = bots.filter((b) => b.id !== "main");
  const byId = new Map(candidates.map((b) => [b.id, b]));

  useEffect(() => {
    if (!open) return;
    setName(edit?.team.name ?? "");
    setMembers(edit?.team.members ?? []);
    setMode(edit?.team.mode ?? "lead");
  }, [open, edit]);

  const toggle = (id: string) =>
    setMembers((m) => (m.includes(id) ? m.filter((x) => x !== id) : [...m, id]));
  const makeLead = (id: string) => setMembers((m) => [id, ...m.filter((x) => x !== id)]);

  async function save() {
    if (!name.trim() || members.length === 0 || busy) return;
    setBusy(true);
    try {
      if (edit) {
        const { team } = await updateTeam(edit.sessionId, { name: name.trim(), members, mode });
        toast("Time atualizado", "success");
        onUpdated?.(team);
      } else {
        const { session_id, team } = await createTeam({ name: name.trim(), members, mode });
        toast("Time criado", "success");
        onCreated?.(session_id, team.members[0] ?? members[0]);
      }
      onClose();
    } catch (e) {
      toast(`Não foi possível salvar o time: ${e instanceof Error ? e.message : e}`, "error");
    } finally {
      setBusy(false);
    }
  }

  async function dissolve() {
    if (!edit || busy) return;
    setBusy(true);
    try {
      await dissolveTeam(edit.sessionId);
      toast("Time desfeito — a conversa continua com o líder", "success");
      onUpdated?.(null);
      onClose();
    } catch (e) {
      toast(`Não foi possível desfazer o time: ${e instanceof Error ? e.message : e}`, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      title={edit ? "Editar time" : "Novo time"}
      onClose={onClose}
      actions={
        <>
          {edit && <Button variant="destructive" onClick={() => void dissolve()} disabled={busy}>Desfazer time</Button>}
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" onClick={() => void save()} disabled={!name.trim() || members.length === 0 || busy}>
            {edit ? "Salvar" : "Criar time"}
          </Button>
        </>
      }
    >
      <div className="bots-stack">
        <p className="muted bots-note">
          Um time é um chat em grupo: use @menção para falar com um membro. O primeiro membro é o líder e responde quando ninguém é mencionado.
        </p>
        <Input label="Nome do time" autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="ex.: Squad de conteúdo" />
        <div>
          <span className="t-label-caps">
            Membros ({members.length}{members.length ? ` — líder: ${byId.get(members[0])?.name ?? "?"}` : ""})
          </span>
          <div className="team-members">
            {candidates.length === 0 && <p className="muted bots-note">Nenhum bot ainda — crie um primeiro.</p>}
            {candidates.map((b) => {
              const on = members.includes(b.id);
              return (
                <label key={b.id} className={`team-member ${on ? "on" : ""}`}>
                  <input type="checkbox" checked={on} onChange={() => toggle(b.id)} />
                  <span className="team-dot" style={{ background: b.color || "var(--accent)" }} />
                  <span className="team-member-name">{b.name}</span>
                  <span className="muted">@{b.handle}</span>
                  {on && members[0] === b.id && <span className="team-lead-tag">líder</span>}
                  {on && members[0] !== b.id && (
                    <button type="button" className="team-link" onClick={(e) => { e.preventDefault(); makeLead(b.id); }}>
                      tornar líder
                    </button>
                  )}
                </label>
              );
            })}
          </div>
        </div>
        <div>
          <span className="t-label-caps">Respostas</span>
          <div className="team-modes">
            {([
              ["lead", "O líder responde", "O líder responde, a menos que você mencione outro membro."],
              ["round", "Todos respondem", "Cada membro responde em turno — uma mesa redonda."],
            ] as const).map(([v, title, hint]) => (
              <label key={v} className={`team-mode ${mode === v ? "on" : ""}`}>
                <input type="radio" name="team-mode" checked={mode === v} onChange={() => setMode(v)} />
                <span><strong>{title}</strong><span className="muted"> {hint}</span></span>
              </label>
            ))}
          </div>
        </div>
      </div>
    </Dialog>
  );
}
