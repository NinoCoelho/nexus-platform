// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { Settings2, UserRound } from "lucide-react";
import { Button } from "../Button";
import { Input } from "../Input";
import { ConfirmDialog, Dialog } from "../ui";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { useRemoteChange } from "../../hooks/useRemoteChange";
import { IconByName, type BotItem } from "../chat/bots";
import { ActivityDialog } from "./ActivityDialog";
import { assigneeLabel } from "../common/AssigneePicker";
import { CardDialog, priorityLabel } from "./CardDialog";
import { CardStatusBadge } from "./CardStatusBadge";
import { FilterBar, NO_FILTERS, isFiltering, matches, type Filters } from "./FilterBar";
import { BoardDialog, LaneDialog } from "./PromptDialogs";
import { kanban, type Board, type Card, type Lane } from "./api";
import { writtenComments } from "./historyModel";
import { AUTO_LANE_COLORS, useLaneMeta } from "./meta";
import "./kanban.css";

const CARD_MIME = "application/x-kb-card";
const LANE_MIME = "application/x-kb-lane";

type Dlg =
  | { k: "card"; card?: Card; lane: string }
  | { k: "activity"; card: Card }
  | { k: "lane"; lane: Lane }
  | { k: "board" }
  | { k: "newlane" };

type Del = { k: "card"; card: Card } | { k: "lane"; lane: Lane } | { k: "board" };

const today = () => new Date().toISOString().slice(0, 10);

/** Applies the move to local state (optimistic); `position` is the index at the destination, as in the engine. */
function moveLocal(board: Board, cardId: string, laneId: string, position?: number): Board {
  let moved: Card | undefined;
  const lanes = board.lanes.map((l) => {
    const i = l.cards.findIndex((c) => c.id === cardId);
    if (i < 0) return l;
    moved = l.cards[i];
    return { ...l, cards: l.cards.filter((_, j) => j !== i) };
  });
  const m = moved;
  if (!m) return board;
  return {
    ...board,
    lanes: lanes.map((l) => {
      if (l.id !== laneId) return l;
      const cards = [...l.cards];
      if (position === undefined || position >= cards.length) cards.push(m);
      else cards.splice(Math.max(0, position), 0, m);
      return { ...l, cards };
    }),
  };
}

export function BoardView({ path, onBack, onGone, onMoved }: { path: string; onBack: () => void; onGone: () => void; onMoved: (newPath: string) => void }) {
  const { t } = useT();
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [dlg, setDlg] = useState<Dlg | null>(null);
  const [del, setDel] = useState<Del | null>(null);
  const [laneName, setLaneName] = useState("");
  const [overLane, setOverLane] = useState("");
  const [overCard, setOverCard] = useState("");
  const [bots, setBots] = useState<BotItem[]>([]);
  const dragging = useRef(false);
  const dlgRef = useRef<Dlg | null>(null);
  dlgRef.current = dlg;
  
  // Edits by other people on a shared board: auto-reload when idle, else offer a refresh.
  const reloadRef = useRef<() => Promise<void>>(async () => {});
  const remote = useRemoteChange([path], {
    isIdle: () => !dragging.current && dlgRef.current === null,
    onChange: () => void reloadRef.current(),
  });
  const mark = remote.mark;
  const reload = useCallback(async () => {
    try {
      await mark();
      setBoard(await kanban.getBoard(path));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [path, mark]);
  reloadRef.current = reload;
  useEffect(() => { void reload(); }, [reload]);
  // Bots are fetched once: lane.bot (handle) resolves to the executor's icon/color.
  useEffect(() => {
    void api<BotItem[]>("GET", "/api/bots").then((l) => setBots(Array.isArray(l) ? l : [])).catch(() => setBots([]));
  }, []);
  const { meta } = useLaneMeta(path, board?.lanes, reload);

  // While an agent is running on some card, keep following the status.
  const anyRunning = !!board?.lanes.some((l) => l.cards.some((c) => c.status === "running"));
  useEffect(() => {
    if (!anyRunning) return;
    const t = window.setInterval(() => { if (!dragging.current) void reload(); }, 3000);
    return () => window.clearInterval(t);
  }, [anyRunning, reload]);

  async function act(fn: () => Promise<unknown>) {
    setError("");
    try { await fn(); } catch (e) { setError(errorMessage(e)); }
    await reload();
  }

  function dropCard(cardId: string, laneId: string, position?: number) {
    if (!board) return;
    setBoard(moveLocal(board, cardId, laneId, position));
    void act(() => kanban.patchCard(path, cardId, { lane: laneId, ...(position === undefined ? {} : { position }) }));
  }

  function dropLane(laneId: string, position: number) {
    if (!board) return;
    const lane = board.lanes.find((l) => l.id === laneId);
    if (!lane) return;
    const rest = board.lanes.filter((l) => l.id !== laneId);
    rest.splice(Math.min(position, rest.length), 0, lane);
    setBoard({ ...board, lanes: rest });
    void act(() => kanban.patchLane(path, laneId, { position }));
  }

  if (!board) {
    return (
      <div className="kb kbx-board">
        <div className="kanban-toolbar kb-toolbar"><Button variant="ghost" size="compact" onClick={onBack}>{t("kanban.board.back")}</Button></div>
        {error ? <p className="banner kb-banner" role="alert">{error}</p> : <p className="kb-loading kbx-pad">{t("kanban.board.loading")}</p>}
      </div>
    );
  }

  const total = board.lanes.reduce((n, l) => n + l.cards.length, 0);
  const filtering = isFiltering(filters);
  const dialogCard = dlg?.k === "card" ? dlg : null;
  // Keeps the dialog card in sync with the reloaded board (status, edits).
  const liveCard = (c?: Card) => (c ? board.lanes.flatMap((l) => l.cards).find((x) => x.id === c.id) ?? c : undefined);
  const laneOf = (id: string) => board.lanes.find((l) => l.cards.some((c) => c.id === id))?.id;

  return (
    <div className="kb kbx-board">
      <div className="kanban-toolbar kb-toolbar">
        <Button variant="ghost" size="compact" onClick={onBack}>{t("kanban.board.back")}</Button>
        <h2 className="kb-title">{board.title}</h2>
        <span className="kb-total">{t("kanban.board.cards", { n: total })}</span>
        <Button size="compact" variant="ghost" onClick={() => setDlg({ k: "board" })}>{t("kanban.board.settings")}</Button>
        <Button size="compact" variant="ghost" onClick={() => setDel({ k: "board" })}>{t("kanban.board.delete")}</Button>
        <Button size="compact" variant="secondary" onClick={() => { setLaneName(""); setDlg({ k: "newlane" }); }}>{t("kanban.board.addLane")}</Button>
        <Button size="compact" variant="primary" disabled={board.lanes.length === 0} onClick={() => setDlg({ k: "card", lane: board.lanes[0]?.id ?? "" })}>{t("kanban.board.addCard")}</Button>
      </div>
      <FilterBar filters={filters} onChange={setFilters} />
      {error && <p className="banner kb-banner" role="alert">{error}</p>}
      {remote.stale && (
        <p className="banner kb-banner kb-stale" role="status">
          {t("kanban.board.changedRemote")}{" "}
          <Button size="compact" variant="secondary" onClick={() => void reload()}>{t("kanban.board.refresh")}</Button>
        </p>
      )}

      <div className="kanban-columns kb-columns kbx-columns">
        {board.lanes.map((lane, li) => {
          const m = meta[lane.id] ?? {};
          const shown = lane.cards.filter((c) => matches(c, filters));
          const over = !!m.wip && lane.cards.length > m.wip;
          const bot = lane.bot ? bots.find((b) => b.handle === lane.bot) : undefined;
          const auto = lane.bot && lane.prompt ? t("kanban.lane.botTitle", { handle: lane.bot })
            : lane.prompt ? t("kanban.lane.defineBotTitle") : t("kanban.lane.noAutomationTitle");
          return (
            <section
              key={lane.id}
              className={`kanban-col kb-col kbx-lane${overLane === lane.id ? " drag-over" : ""} c-${m.color ?? AUTO_LANE_COLORS[li % 5]}`}
              aria-label={lane.title}
              onDragOver={(e) => {
                if (!e.dataTransfer.types.includes(CARD_MIME) && !e.dataTransfer.types.includes(LANE_MIME)) return;
                e.preventDefault();
                e.dataTransfer.dropEffect = "move";
                if (overLane !== lane.id) setOverLane(lane.id);
              }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) { setOverLane(""); setOverCard(""); } }}
              onDrop={(e) => {
                e.preventDefault();
                setOverLane(""); setOverCard("");
                const cid = e.dataTransfer.getData(CARD_MIME);
                const lid = e.dataTransfer.getData(LANE_MIME);
                if (cid) dropCard(cid, lane.id);
                else if (lid && lid !== lane.id) dropLane(lid, li);
              }}
            >
              <h3
                className="kb-col-head kbx-lane-head"
                draggable
                onDragStart={(e) => { dragging.current = true; e.dataTransfer.setData(LANE_MIME, lane.id); e.dataTransfer.effectAllowed = "move"; }}
                onDragEnd={() => { dragging.current = false; setOverLane(""); }}
              >
                <span className="kbx-lane-title" title={t("kanban.lane.dragTitle")}>{lane.title}</span>
                <span className={`kb-count${over ? " kbx-over" : ""}`} title={m.wip ? t("kanban.lane.wipTitle", { n: m.wip }) : undefined}>
                  {filtering ? `${shown.length}/` : ""}{lane.cards.length}{m.wip ? ` / ${m.wip}` : ""}
                </span>
                <button type="button" className="kbx-icon kbx-lane-agent" aria-label={`${t("kanban.lane.configAria", { lane: lane.title })} — ${auto}`} title={auto} onClick={() => setDlg({ k: "lane", lane })}>
                  {lane.bot && lane.prompt ? <IconByName name={bot?.icon || "Bot"} size={16} color={bot?.color} />
                    : lane.prompt ? <Settings2 size={16} color="var(--warning)" />
                    : <UserRound size={16} />}
                </button>
                <span className="kbx-lane-tools">
                  <button type="button" className="kbx-icon" aria-label={t("kanban.lane.moveLeft", { lane: lane.title })} disabled={li === 0} onClick={() => dropLane(lane.id, li - 1)}>‹</button>
                  <button type="button" className="kbx-icon" aria-label={t("kanban.lane.moveRight", { lane: lane.title })} disabled={li === board.lanes.length - 1} onClick={() => dropLane(lane.id, li + 1)}>›</button>
                  <button type="button" className="kbx-icon" aria-label={t("kanban.lane.deleteAria", { lane: lane.title })} onClick={() => setDel({ k: "lane", lane })}>×</button>
                </span>
              </h3>

              <div className="kbx-lane-list">
              {shown.map((card) => (
                <div
                  key={card.id}
                  className={`kanban-card kb-card kbx-card${overCard === card.id ? " kbx-drop-before" : ""}`}
                  role="button"
                  tabIndex={0}
                  draggable
                  onClick={() => setDlg({ k: "card", card, lane: lane.id })}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setDlg({ k: "card", card, lane: lane.id }); } }}
                  onDragStart={(e) => { dragging.current = true; e.stopPropagation(); e.dataTransfer.setData(CARD_MIME, card.id); e.dataTransfer.effectAllowed = "move"; }}
                  onDragEnd={() => { dragging.current = false; setOverLane(""); setOverCard(""); }}
                  onDragOver={(e) => {
                    if (!e.dataTransfer.types.includes(CARD_MIME)) return;
                    e.preventDefault(); e.stopPropagation();
                    e.dataTransfer.dropEffect = "move";
                    if (overLane !== lane.id) setOverLane(lane.id);
                    if (overCard !== card.id) setOverCard(card.id);
                  }}
                  onDrop={(e) => {
                    const cid = e.dataTransfer.getData(CARD_MIME);
                    if (!cid) return;
                    e.preventDefault(); e.stopPropagation();
                    setOverLane(""); setOverCard("");
                    if (cid !== card.id) dropCard(cid, lane.id, lane.cards.findIndex((c) => c.id === card.id));
                  }}
                >
                  <div className="kanban-card-title kb-card-title">
                    {card.completed_at && <span className="kbx-done-mark" title={t("kanban.card.completedBy", { who: card.completed_by ?? "" })} aria-label={t("kanban.card.completedBy", { who: card.completed_by ?? "" })}>✓</span>}
                    {card.title}
                  </div>
                  <div className="kb-card-meta kbx-meta">
                    <CardStatusBadge card={card} boardPath={path} maxRetries={board.card_max_retries} onChanged={reload} />
                    {card.priority && <span className={`kb-chip kbx-prio-${card.priority}`}>{priorityLabel(card.priority)}</span>}
                    {writtenComments(card).length > 0 && <span className="kb-chip kbx-ncomments" title={t("kanban.comments.count", { n: writtenComments(card).length })}>💬 {writtenComments(card).length}</span>}
                    {card.due && <span className={`kb-due${card.due < today() && !card.completed_at && !lane.done && !(board.lanes.every((l) => !l.done) && lane.id === board.lanes[board.lanes.length - 1]?.id) ? " kbx-late" : ""}`}>{t("kanban.card.due", { date: card.due })}</span>}
                  </div>
                  {((card.labels?.length ?? 0) > 0 || (card.assignees?.length ?? 0) > 0) && (
                    <div className="kb-card-meta kbx-meta">
                      {card.labels?.map((l) => <span key={l} className="kbx-tag">#{l}</span>)}
                      {card.assignees?.map((a) => <span key={a} className="kbx-tag" title={a}>@{assigneeLabel(a).replace(/^@/, "")}</span>)}
                    </div>
                  )}
                </div>
              ))}
              {shown.length === 0 && (
                <p className="kb-lane-empty">{filtering && lane.cards.length > 0 ? t("kanban.lane.noMatch") : t("kanban.lane.empty")}</p>
              )}
              </div>
              <button type="button" className="kbx-add" onClick={() => setDlg({ k: "card", lane: lane.id })}>{t("kanban.lane.addCard")}</button>
            </section>
          );
        })}
        {board.lanes.length === 0 && (
          <p className="kb-lane-empty kbx-pad">{t("kanban.board.noLanes")}</p>
        )}
      </div>

      {dialogCard && (
        <CardDialog
          key={dialogCard.card?.id ?? "new"}
          boardPath={path}
          lanes={board.lanes}
          card={liveCard(dialogCard.card)}
          laneId={dialogCard.card ? (laneOf(dialogCard.card.id) ?? dialogCard.lane) : dialogCard.lane}
          onClose={() => setDlg(null)}
          onChanged={reload}
          onDelete={(card) => setDel({ k: "card", card })}
          onActivity={(card) => setDlg({ k: "activity", card })}
        />
      )}
      {dlg?.k === "activity" && <ActivityDialog boardPath={path} card={liveCard(dlg.card) ?? dlg.card} onClose={() => setDlg({ k: "card", card: dlg.card, lane: laneOf(dlg.card.id) ?? "" })} />}
      {dlg?.k === "lane" && (
        <LaneDialog
          boardPath={path}
          lane={dlg.lane}
          meta={meta[dlg.lane.id] ?? {}}
          onClose={() => setDlg(null)}
          onSaved={reload}
        />
      )}
      {dlg?.k === "board" && <BoardDialog board={board} onClose={() => setDlg(null)} onSaved={reload} onMoved={onMoved} />}

      <Dialog
        open={dlg?.k === "newlane"}
        title={t("kanban.newLane.title")}
        onClose={() => setDlg(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setDlg(null)}>{t("kanban.action.cancel")}</Button>
            <Button variant="primary" disabled={!laneName.trim()} onClick={() => { const name = laneName.trim(); setDlg(null); void act(() => kanban.addLane(path, name)); }}>{t("kanban.newLane.create")}</Button>
          </>
        }
      >
        <form className="kbx-form" onSubmit={(e) => { e.preventDefault(); const name = laneName.trim(); if (name) { setDlg(null); void act(() => kanban.addLane(path, name)); } }}>
          <label className="kbx-field"><span>{t("kanban.newLane.name")}</span><Input autoFocus value={laneName} onChange={(e) => setLaneName(e.target.value)} placeholder={t("kanban.newLane.placeholder")} /></label>
        </form>
      </Dialog>

      <ConfirmDialog
        open={del !== null}
        title={del?.k === "lane" ? t("kanban.delete.laneTitle") : del?.k === "board" ? t("kanban.delete.boardTitle") : t("kanban.delete.cardTitle")}
        message={
          del?.k === "lane" ? t("kanban.delete.lane", { title: del.lane.title, n: del.lane.cards.length })
          : del?.k === "board" ? t("kanban.delete.board", { title: board.title, path })
          : t("kanban.delete.card", { title: del?.k === "card" ? del.card.title : "" })
        }
        confirmLabel={t("kanban.action.delete")}
        destructive
        onConfirm={() => {
          if (!del) return;
          if (del.k === "card") { const id = del.card.id; setDlg(null); void act(() => kanban.deleteCard(path, id)); }
          else if (del.k === "lane") { const id = del.lane.id; void act(() => kanban.deleteLane(path, id)); }
          else void kanban.deleteBoard(path).then(onGone).catch((e) => setError(errorMessage(e)));
        }}
        onClose={() => setDel(null)}
      />
    </div>
  );
}
