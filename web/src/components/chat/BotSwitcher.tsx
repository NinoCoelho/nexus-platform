// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { ChevronDown, Copy, MoreHorizontal, Plus, Users } from "lucide-react";
import { Input } from "../Input";
import { TeamDialog } from "../bots/TeamDialog";
import { applyBotOrder, listTeams, loadBotOrder, moveBefore, saveBotOrder, type TeamSummary } from "../bots/botsApi";
import "../bots/bots.css";
import { IconByName, type BotItem } from "./bots";
import { useT } from "../../i18n";

type Props = {
  bots: BotItem[];
  filtered: BotItem[];
  selected: BotItem;
  working: boolean; // the open bot is responding
  /** Unread notices per bot id. */
  unread?: Record<string, number>;
  open: boolean;
  setOpen: (v: boolean) => void;
  search: string;
  setSearch: (v: string) => void;
  contextMatches: Record<string, string>;
  onSelect: (id: string) => void;
  onMenu: (bot: BotItem, rect: DOMRect) => void;
  onNew: () => void;
  /** Duplicates the bot (creates a copy). Without the prop, the button doesn't show. */
  onDuplicate?: (bot: BotItem) => void;
  /** Opens a team chat (session + lead bot). Without the prop, the teams section is hidden. */
  onOpenTeam?: (sessionId: string, leadId: string) => void;
  /** Team name when the open chat is a team's: shown in place of the lead bot. */
  teamName?: string | null;
};

/** Header bot picker: search, list with "working" state and a per-bot menu. */
export function BotSwitcher(p: Props) {
  const { t } = useT();
  const { selected, open, setOpen, search, contextMatches } = p;
  const term = search.trim().toLowerCase();
  const [order, setOrder] = useState<string[]>(loadBotOrder);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [teams, setTeams] = useState<TeamSummary[]>([]);
  const [teamDialog, setTeamDialog] = useState(false);
  const list = applyBotOrder(p.filtered, order);

  useEffect(() => {
    if (!open || !p.onOpenTeam) return;
    listTeams().then(setTeams).catch(() => setTeams([]));
  }, [open, p.onOpenTeam]);

  function drop(target: string) {
    if (dragId && dragId !== "main" && target !== "main") {
      const next = moveBefore(applyBotOrder(p.bots, order).map((b) => b.id), dragId, target);
      setOrder(next);
      saveBotOrder(next);
    }
    setDragId(null);
    setOverId(null);
  }
  const icon = (bot: BotItem) => <IconByName name={bot.icon || "Sparkles"} size={16} color={bot.color || "#6d4acb"} />;
  return (
    <div className="bot-switch">
      <button
        className="bot-switch-btn"
        onClick={() => setOpen(!open)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={t("chat.switcher.change")}
      >
        <span className={`bot-avatar ${p.working ? "working" : ""}`} style={{ color: selected.color || "var(--accent)" }}>
          {p.teamName ? <Users size={16} /> : icon(selected)}
        </span>
        <span className="bot-switch-name">{p.teamName || selected.name}</span>
        {p.bots.some((b) => b.working && b.id !== selected.id) && <span className="bot-switch-dot" title={t("chat.switcher.otherWorking")} />}
        {p.bots.some((b) => p.unread?.[b.id] && b.id !== selected.id) && <span className="bot-switch-dot unread" title={t("chat.switcher.otherUnread")} />}
        <ChevronDown size={15} />
      </button>
      {open && (
        <>
          <div className="bot-switch-scrim" onMouseDown={() => setOpen(false)} />
          <div className="bot-switch-pop">
            <Input
              autoFocus
              placeholder={t("chat.switcher.search")}
              value={search}
              onChange={(e) => p.setSearch(e.target.value)}
              onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
            />
            <div className="bot-list">
              {list.map((b) => (
                <div
                  key={b.id}
                  className={`bot-item ${b.id === selected.id ? "active" : ""} ${overId === b.id && dragId !== b.id ? "drop-before" : ""}`}
                  draggable={b.id !== "main" && !term}
                  onDragStart={() => setDragId(b.id)}
                  onDragOver={(e) => { if (dragId && b.id !== "main") { e.preventDefault(); setOverId(b.id); } }}
                  onDrop={(e) => { e.preventDefault(); drop(b.id); }}
                  onDragEnd={() => { setDragId(null); setOverId(null); }}
                  onClick={() => { p.onSelect(b.id); setOpen(false); }}
                >
                  <span className={`bot-avatar ${b.working || (b.id === selected.id && p.working) ? "working" : ""}`} style={{ color: b.color || "var(--accent)" }}>
                    {icon(b)}
                  </span>
                  <span className="bot-item-meta">
                    <span className="bot-item-name">{b.name}</span>
                    <span className="bot-item-last">
                      {term && contextMatches[b.session_id]
                        ? t("chat.switcher.inContext", { text: contextMatches[b.session_id] })
                        : b.lastMessage || t("chat.switcher.newBot")}
                    </span>
                  </span>
                  {!!p.unread?.[b.id] && (
                    <span className="bot-item-unread" aria-label={t("chat.switcher.unread", { n: p.unread[b.id] })}>
                      {p.unread[b.id] > 9 ? "9+" : p.unread[b.id]}
                    </span>
                  )}
                  {p.onDuplicate && b.id !== "main" && (
                    <button
                      className="icon-btn bot-more"
                      title={t("chat.switcher.duplicate")}
                      aria-label={t("chat.switcher.duplicateName", { name: b.name })}
                      onClick={(e) => { e.stopPropagation(); p.onDuplicate?.(b); }}
                    >
                      <Copy size={14} />
                    </button>
                  )}
                  <button
                    className="icon-btn bot-more"
                    title={t("chat.switcher.botMenu")}
                    onClick={(e) => {
                      e.stopPropagation();
                      p.onMenu(b, (e.currentTarget as HTMLElement).getBoundingClientRect());
                    }}
                  >
                    <MoreHorizontal size={14} />
                  </button>
                </div>
              ))}
              {p.filtered.length === 0 && <p className="muted" style={{ padding: "var(--space-2)" }}>{t("chat.switcher.none")}</p>}
            </div>
            {p.onOpenTeam && teams.length > 0 && (
              <div className="bot-switch-teams">
                <span className="t-label-caps">{t("chat.switcher.teams")}</span>
                {teams.map((tm) => (
                  <button
                    key={tm.session_id}
                    className="team-row"
                    onClick={() => { setOpen(false); p.onOpenTeam?.(tm.session_id, tm.members[0]?.id ?? ""); }}
                    disabled={!tm.members[0]}
                  >
                    <Users size={14} aria-hidden />
                    <span className="bot-item-meta">
                      <span className="bot-item-name">{tm.name}</span>
                      <span className="bot-item-last">{tm.members.map((m) => `@${m.handle}`).join(" ")}</span>
                    </span>
                  </button>
                ))}
              </div>
            )}
            <button className="bot-switch-new" onClick={() => { setOpen(false); p.onNew(); }}>
              <Plus size={15} /> {t("chat.switcher.newBotBtn")}
            </button>
            {p.onOpenTeam && (
              <button className="bot-switch-new" onClick={() => { setOpen(false); setTeamDialog(true); }}>
                <Users size={15} /> {t("chat.switcher.newTeam")}
              </button>
            )}
          </div>
        </>
      )}
      {p.onOpenTeam && (
        <TeamDialog
          open={teamDialog}
          bots={p.bots}
          onClose={() => setTeamDialog(false)}
          onCreated={(sid, lead) => p.onOpenTeam?.(sid, lead)}
        />
      )}
    </div>
  );
}
