// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Dialog } from "../ui";
import { toast } from "../ui";
import { Button } from "../Button";
import { Input } from "../Input";
import { errorMessage, useT } from "../../i18n";
import type { BotItem } from "../chat/bots";
import { createTeam, dissolveTeam, updateTeam, type TeamInfo, type TeamMode } from "./botsApi";
import "./bots.css";

type Props = {
  open: boolean;
  bots: BotItem[];
  onClose: () => void;
  /** Editing: team session + current state. Absent = creating. */
  edit?: { sessionId: string; team: TeamInfo } | null;
  /** Created: opens the team chat (session + leader bot). */
  onCreated?: (sessionId: string, leadId: string) => void;
  /** Editado ou desfeito (team = null). */
  onUpdated?: (team: TeamInfo | null) => void;
};

/** Creates/edits a team (group chat): name, members (the first is the leader) and reply mode. */
export function TeamDialog({ open, bots, onClose, edit, onCreated, onUpdated }: Props) {
  const { t } = useT();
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
        toast(t("skills.bots.team.updated"), "success");
        onUpdated?.(team);
      } else {
        const { session_id, team } = await createTeam({ name: name.trim(), members, mode });
        toast(t("skills.bots.team.created"), "success");
        onCreated?.(session_id, team.members[0] ?? members[0]);
      }
      onClose();
    } catch (e) {
      toast(t("skills.bots.team.saveFailed", { error: errorMessage(e) }), "error");
    } finally {
      setBusy(false);
    }
  }

  async function dissolve() {
    if (!edit || busy) return;
    setBusy(true);
    try {
      await dissolveTeam(edit.sessionId);
      toast(t("skills.bots.team.dissolved"), "success");
      onUpdated?.(null);
      onClose();
    } catch (e) {
      toast(t("skills.bots.team.dissolveFailed", { error: errorMessage(e) }), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      title={edit ? t("skills.bots.team.titleEdit") : t("skills.bots.team.titleNew")}
      onClose={onClose}
      actions={
        <>
          {edit && <Button variant="destructive" onClick={() => void dissolve()} disabled={busy}>{t("skills.bots.team.dissolve")}</Button>}
          <Button variant="ghost" onClick={onClose}>{t("skills.common.cancel")}</Button>
          <Button variant="primary" onClick={() => void save()} disabled={!name.trim() || members.length === 0 || busy}>
            {edit ? t("skills.common.save") : t("skills.bots.team.create")}
          </Button>
        </>
      }
    >
      <div className="bots-stack">
        <p className="muted bots-note">
          {t("skills.bots.team.note")}
        </p>
        <Input label={t("skills.bots.team.name")} autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={t("skills.bots.team.namePh")} />
        <div>
          <span className="t-label-caps">
            {members.length ? t("skills.bots.team.membersLead", { n: members.length, lead: byId.get(members[0])?.name ?? "?" }) : t("skills.bots.team.members", { n: members.length })}
          </span>
          <div className="team-members">
            {candidates.length === 0 && <p className="muted bots-note">{t("skills.bots.team.noBots")}</p>}
            {candidates.map((b) => {
              const on = members.includes(b.id);
              return (
                <label key={b.id} className={`team-member ${on ? "on" : ""}`}>
                  <input type="checkbox" checked={on} onChange={() => toggle(b.id)} />
                  <span className="team-dot" style={{ background: b.color || "var(--accent)" }} />
                  <span className="team-member-name">{b.name}</span>
                  <span className="muted">@{b.handle}</span>
                  {on && members[0] === b.id && <span className="team-lead-tag">{t("skills.bots.chips.lead")}</span>}
                  {on && members[0] !== b.id && (
                    <button type="button" className="team-link" onClick={(e) => { e.preventDefault(); makeLead(b.id); }}>
                      {t("skills.bots.team.makeLead")}
                    </button>
                  )}
                </label>
              );
            })}
          </div>
        </div>
        <div>
          <span className="t-label-caps">{t("skills.bots.team.replies")}</span>
          <div className="team-modes">
            {([
              ["lead", t("skills.bots.team.modeLeadTitle"), t("skills.bots.team.modeLeadHint")],
              ["round", t("skills.bots.team.modeRoundTitle"), t("skills.bots.team.modeRoundHint")],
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
