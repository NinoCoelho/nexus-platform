import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../Button";
import { Input } from "../Input";
import { ConfirmDialog, Dialog } from "../ui";
import { ActivityDialog } from "./ActivityDialog";
import { CardDialog, PRIORITY_LABEL, STATUS_LABEL } from "./CardDialog";
import { FilterBar, NO_FILTERS, isFiltering, matches, type Filters } from "./FilterBar";
import { BoardDialog, LaneDialog } from "./PromptDialogs";
import { kanban, type Board, type Card, type Lane } from "./api";
import { useLaneMeta } from "./meta";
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

/** Aplica o movimento no estado local (otimista); `position` é o índice no destino, como no engine. */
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
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [dlg, setDlg] = useState<Dlg | null>(null);
  const [del, setDel] = useState<Del | null>(null);
  const [laneName, setLaneName] = useState("");
  const [overLane, setOverLane] = useState("");
  const [overCard, setOverCard] = useState("");
  const dragging = useRef(false);
  
  const reload = useCallback(async () => {
    try {
      setBoard(await kanban.getBoard(path));
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [path]);
  useEffect(() => { void reload(); }, [reload]);
  const { meta } = useLaneMeta(path, board?.lanes, reload);

  // Enquanto há agente rodando em algum card, acompanha o status.
  const anyRunning = !!board?.lanes.some((l) => l.cards.some((c) => c.status === "running"));
  useEffect(() => {
    if (!anyRunning) return;
    const t = window.setInterval(() => { if (!dragging.current) void reload(); }, 3000);
    return () => window.clearInterval(t);
  }, [anyRunning, reload]);

  async function act(fn: () => Promise<unknown>) {
    setError("");
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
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
        <div className="kanban-toolbar kb-toolbar"><Button variant="ghost" size="compact" onClick={onBack}>← Boards</Button></div>
        {error ? <p className="banner kb-banner" role="alert">{error}</p> : <p className="kb-loading kbx-pad">Carregando board…</p>}
      </div>
    );
  }

  const total = board.lanes.reduce((n, l) => n + l.cards.length, 0);
  const filtering = isFiltering(filters);
  const dialogCard = dlg?.k === "card" ? dlg : null;
  // Mantém o card do diálogo sincronizado com o board recarregado (status, edições).
  const liveCard = (c?: Card) => (c ? board.lanes.flatMap((l) => l.cards).find((x) => x.id === c.id) ?? c : undefined);
  const laneOf = (id: string) => board.lanes.find((l) => l.cards.some((c) => c.id === id))?.id;

  return (
    <div className="kb kbx-board">
      <div className="kanban-toolbar kb-toolbar">
        <Button variant="ghost" size="compact" onClick={onBack}>← Boards</Button>
        <h2 className="kb-title">{board.title}</h2>
        <span className="kb-total">{total} {total === 1 ? "card" : "cards"}</span>
        <Button size="compact" variant="ghost" onClick={() => setDlg({ k: "board" })}>Configurar</Button>
        <Button size="compact" variant="ghost" onClick={() => setDel({ k: "board" })}>Excluir board</Button>
        <Button size="compact" variant="secondary" onClick={() => { setLaneName(""); setDlg({ k: "newlane" }); }}>+ Coluna</Button>
        <Button size="compact" variant="primary" disabled={board.lanes.length === 0} onClick={() => setDlg({ k: "card", lane: board.lanes[0]?.id ?? "" })}>+ Card</Button>
      </div>
      <FilterBar filters={filters} onChange={setFilters} />
      {error && <p className="banner kb-banner" role="alert">{error}</p>}

      <div className="kanban-columns kb-columns kbx-columns">
        {board.lanes.map((lane, li) => {
          const m = meta[lane.id] ?? {};
          const shown = lane.cards.filter((c) => matches(c, filters));
          const over = !!m.wip && lane.cards.length > m.wip;
          return (
            <section
              key={lane.id}
              className={`kanban-col kb-col kbx-lane${overLane === lane.id ? " drag-over" : ""}${m.color ? ` c-${m.color}` : ""}`}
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
                <span className="kbx-lane-title" title="Arraste para reordenar a coluna">{lane.title}</span>
                <span className={`kb-count${over ? " kbx-over" : ""}`} title={m.wip ? `Limite WIP: ${m.wip}` : undefined}>
                  {filtering ? `${shown.length}/` : ""}{lane.cards.length}{m.wip ? ` / ${m.wip}` : ""}
                </span>
                <span className="kbx-lane-tools">
                  <button type="button" className="kbx-icon" aria-label={`Mover ${lane.title} para a esquerda`} disabled={li === 0} onClick={() => dropLane(lane.id, li - 1)}>‹</button>
                  <button type="button" className="kbx-icon" aria-label={`Mover ${lane.title} para a direita`} disabled={li === board.lanes.length - 1} onClick={() => dropLane(lane.id, li + 1)}>›</button>
                  <button type="button" className="kbx-icon" aria-label={`Configurar ${lane.title}`} title={lane.prompt ? "Configurar (automação ativa)" : "Configurar coluna"} onClick={() => setDlg({ k: "lane", lane })}>
                    {lane.prompt ? "⚙•" : "⚙"}
                  </button>
                  <button type="button" className="kbx-icon" aria-label={`Excluir ${lane.title}`} onClick={() => setDel({ k: "lane", lane })}>×</button>
                </span>
              </h3>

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
                  <div className="kanban-card-title kb-card-title">{card.title}</div>
                  <div className="kb-card-meta kbx-meta">
                    {card.status && <span className={`kbx-status ${card.status}`}>{STATUS_LABEL[card.status]}</span>}
                    {card.priority && <span className={`kb-chip kbx-prio-${card.priority}`}>{PRIORITY_LABEL[card.priority]}</span>}
                    {card.due && <span className={`kb-due${card.due < today() && lane.id !== board.lanes[board.lanes.length - 1]?.id ? " kbx-late" : ""}`}>prazo {card.due}</span>}
                  </div>
                  {((card.labels?.length ?? 0) > 0 || (card.assignees?.length ?? 0) > 0) && (
                    <div className="kb-card-meta kbx-meta">
                      {card.labels?.map((l) => <span key={l} className="kbx-tag">#{l}</span>)}
                      {card.assignees?.map((a) => <span key={a} className="kbx-tag">@{a}</span>)}
                    </div>
                  )}
                </div>
              ))}
              {shown.length === 0 && (
                <p className="kb-lane-empty">{filtering && lane.cards.length > 0 ? "Nenhum card combina com o filtro." : "Vazia. Arraste um card até aqui."}</p>
              )}
              <button type="button" className="kbx-add" onClick={() => setDlg({ k: "card", lane: lane.id })}>+ Adicionar card</button>
            </section>
          );
        })}
        {board.lanes.length === 0 && (
          <p className="kb-lane-empty kbx-pad">Este board não tem colunas. Use “+ Coluna” para criar a primeira.</p>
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
        title="Nova coluna"
        onClose={() => setDlg(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setDlg(null)}>Cancelar</Button>
            <Button variant="primary" disabled={!laneName.trim()} onClick={() => { const t = laneName.trim(); setDlg(null); void act(() => kanban.addLane(path, t)); }}>Criar coluna</Button>
          </>
        }
      >
        <form className="kbx-form" onSubmit={(e) => { e.preventDefault(); const t = laneName.trim(); if (t) { setDlg(null); void act(() => kanban.addLane(path, t)); } }}>
          <label className="kbx-field"><span>Nome</span><Input autoFocus value={laneName} onChange={(e) => setLaneName(e.target.value)} placeholder="ex.: Em revisão" /></label>
        </form>
      </Dialog>

      <ConfirmDialog
        open={del !== null}
        title={del?.k === "lane" ? "Excluir coluna" : del?.k === "board" ? "Excluir board" : "Excluir card"}
        message={
          del?.k === "lane" ? `Excluir a coluna "${del.lane.title}" e seus ${del.lane.cards.length} cards? Esta ação não pode ser desfeita.`
          : del?.k === "board" ? `Excluir o board "${board.title}" e todos os cards? O arquivo ${path} será removido do vault.`
          : `Excluir "${del?.k === "card" ? del.card.title : ""}"? Esta ação não pode ser desfeita.`
        }
        confirmLabel="Excluir"
        destructive
        onConfirm={() => {
          if (!del) return;
          if (del.k === "card") { const id = del.card.id; setDlg(null); void act(() => kanban.deleteCard(path, id)); }
          else if (del.k === "lane") { const id = del.lane.id; void act(() => kanban.deleteLane(path, id)); }
          else void kanban.deleteBoard(path).then(onGone).catch((e) => setError(String(e instanceof Error ? e.message : e)));
        }}
        onClose={() => setDel(null)}
      />
    </div>
  );
}
