import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { ConfirmDialog, Dialog } from "../components/ui";
import "../styles/kanban.css";

type Card = { id: string; title: string; body?: string; due?: string; priority?: string };
type Lane = { id: string; title: string; cards: Card[] };
type Board = { path: string; title: string; lanes: Lane[] };

export default function Kanban() {
  const [boards, setBoards] = useState<{ path: string; title: string }[]>([]);
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const [newCard, setNewCard] = useState<{ lane: string; title: string } | null>(null);
  const [newBoard, setNewBoard] = useState("");
  const [dragOver, setDragOver] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [openCard, setOpenCard] = useState<{ card: Card; lane: string } | null>(null);
  const [confirmDel, setConfirmDel] = useState<Card | null>(null);

  const refreshBoards = useCallback(async () => {
    try {
      const data = await api<{ boards: { path: string; title: string }[] }>("GET", "/api/vault/kanban/boards");
      setBoards(data.boards ?? []);
    } catch (e) { setError(String(e)); }
    finally { setLoaded(true); }
  }, []);
  useEffect(() => { void refreshBoards(); }, [refreshBoards]);

  const openBoard = useCallback(async (path: string) => {
    setError("");
    try {
      const data = await api<Board>("GET", `/api/vault/kanban?path=${encodeURIComponent(path)}`);
      setBoard(data);
    } catch (e) { setError(String(e)); }
  }, []);

  async function moveCard(cardId: string, lane: string) {
    if (!board) return;
    setError("");
    try {
      await api("PATCH", `/api/vault/kanban/cards/${encodeURIComponent(cardId)}?path=${encodeURIComponent(board.path)}`, { lane });
      await openBoard(board.path);
    } catch (e) { setError(String(e)); }
  }

  async function addCard() {
    if (!board || !newCard) return;
    setError("");
    try {
      await api("POST", `/api/vault/kanban/cards?path=${encodeURIComponent(board.path)}`, {
        lane: newCard.lane,
        title: newCard.title,
      });
      setNewCard(null);
      await openBoard(board.path);
    } catch (e) { setError(String(e)); }
  }

  async function deleteCard(cardId: string) {
    if (!board) return;
    try {
      await api("DELETE", `/api/vault/kanban/cards/${encodeURIComponent(cardId)}?path=${encodeURIComponent(board.path)}`);
      await openBoard(board.path);
    } catch (e) { setError(String(e)); }
  }

  async function createBoard() {
    if (!newBoard.trim()) return;
    setError("");
    try {
      const path = newBoard.trim().endsWith(".md") ? newBoard.trim() : `${newBoard.trim()}.md`;
      await api("POST", "/api/vault/kanban", { path, title: path.split("/").pop()!.replace(".md", ""), columns: ["A fazer", "Fazendo", "Feito"] });
      setNewBoard("");
      await refreshBoards();
      await openBoard(path);
    } catch (e) { setError(String(e)); }
  }

  if (board) {
    const total = board.lanes.reduce((n, l) => n + l.cards.length, 0);
    const openLane = openCard ? board.lanes.find((l) => l.id === openCard.lane) : undefined;
    return (
      <div className="kanban-wrap kb">
        <div className="kanban-toolbar kb-toolbar">
          <Button variant="ghost" size="compact" onClick={() => { setBoard(null); setError(""); }}>← Boards</Button>
          <h2 className="kb-title">{board.title}</h2>
          <span className="kb-total">{total} {total === 1 ? "card" : "cards"}</span>
          <Button variant="primary" size="compact" onClick={() => setNewCard({ lane: board.lanes[0]?.id ?? "", title: "" })}>+ Card</Button>
        </div>
        {error && <p className="banner kb-banner" role="alert">{error}</p>}
        <div className="kanban-columns kb-columns">
          {board.lanes.map((lane) => (
            <section
              key={lane.id}
              className={`kanban-col kb-col${dragOver === lane.id ? " drag-over" : ""}`}
              aria-label={lane.title}
              onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (dragOver !== lane.id) setDragOver(lane.id); }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(""); }}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver("");
                const id = e.dataTransfer.getData("text/plain");
                if (id && id !== `card:${lane.id}`) void moveCard(id, lane.id);
              }}
            >
              <h3 className="kb-col-head">
                <span>{lane.title}</span>
                <span className="kb-count">{lane.cards.length}</span>
              </h3>
              {lane.cards.map((card) => (
                <div
                  key={card.id}
                  className="kanban-card kb-card"
                  role="button"
                  tabIndex={0}
                  draggable
                  onClick={() => setOpenCard({ card, lane: lane.id })}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpenCard({ card, lane: lane.id }); } }}
                  onDragStart={(e) => {
                    e.dataTransfer.setData("text/plain", card.id);
                    e.dataTransfer.effectAllowed = "move";
                  }}
                >
                  <div className="kanban-card-title kb-card-title">{card.title}</div>
                  {(card.due || card.priority) && (
                    <div className="kb-card-meta">
                      {card.priority && <span className="kb-chip">{card.priority}</span>}
                      {card.due && <span className="kb-due">prazo {card.due}</span>}
                    </div>
                  )}
                </div>
              ))}
              {lane.cards.length === 0 && <p className="kb-lane-empty">Vazia. Arraste um card até aqui.</p>}
            </section>
          ))}
        </div>

        <Dialog
          open={newCard !== null}
          wide
          title="Novo card"
          onClose={() => setNewCard(null)}
          actions={
            <>
              <Button variant="ghost" onClick={() => setNewCard(null)}>Cancelar</Button>
              <Button variant="primary" disabled={!newCard?.title.trim()} onClick={() => void addCard()}>Criar card</Button>
            </>
          }
        >
          {newCard && (
            <form className="kb-form" onSubmit={(e) => { e.preventDefault(); if (newCard.title.trim()) void addCard(); }}>
              <label className="kb-field">
                <span>Coluna</span>
                <select className="input" value={newCard.lane} onChange={(e) => setNewCard({ ...newCard, lane: e.target.value })}>
                  {board.lanes.map((l) => <option key={l.id} value={l.id}>{l.title}</option>)}
                </select>
              </label>
              <label className="kb-field">
                <span>Título</span>
                <Input autoFocus placeholder="título do card" value={newCard.title} onChange={(e) => setNewCard({ ...newCard, title: e.target.value })} />
              </label>
            </form>
          )}
        </Dialog>

        <Dialog
          open={openCard !== null}
          wide
          title={openCard?.card.title ?? ""}
          onClose={() => setOpenCard(null)}
          actions={
            <>
              <Button variant="destructive" onClick={() => openCard && setConfirmDel(openCard.card)}>Excluir</Button>
              <span className="kb-spacer" />
              <Button variant="ghost" onClick={() => setOpenCard(null)}>Fechar</Button>
            </>
          }
        >
          {openCard && (
            <div className="kb-detail">
              <p className="kb-detail-lane">em <strong>{openLane?.title}</strong>{openCard.card.priority ? ` · prioridade ${openCard.card.priority}` : ""}{openCard.card.due ? ` · prazo ${openCard.card.due}` : ""}</p>
              {openCard.card.body && <p className="kb-detail-body">{openCard.card.body}</p>}
              <label className="kb-field">
                <span>Mover para</span>
                <select
                  className="input"
                  value=""
                  onChange={(e) => {
                    if (e.target.value) { void moveCard(openCard.card.id, e.target.value); setOpenCard(null); }
                  }}
                >
                  <option value="">escolher coluna…</option>
                  {board.lanes.filter((l) => l.id !== openCard.lane).map((l) => (
                    <option key={l.id} value={l.id}>{l.title}</option>
                  ))}
                </select>
              </label>
            </div>
          )}
        </Dialog>

        <ConfirmDialog
          open={confirmDel !== null}
          title="Excluir card"
          message={`Excluir "${confirmDel?.title ?? ""}"? Esta ação não pode ser desfeita.`}
          confirmLabel="Excluir"
          destructive
          onConfirm={() => { if (confirmDel) { void deleteCard(confirmDel.id); setOpenCard(null); } }}
          onClose={() => setConfirmDel(null)}
        />
      </div>
    );
  }

  const createForm = (
    <form className="kb-create" onSubmit={(e) => { e.preventDefault(); void createBoard(); }}>
      <Input aria-label="novo board" placeholder="novo board (ex.: projetos/board.md)" value={newBoard} onChange={(e) => setNewBoard(e.target.value)} />
      <Button type="submit" variant="primary" size="compact" disabled={!newBoard.trim()}>Criar board</Button>
    </form>
  );

  return (
    <div className="kb kb-home">
      <header className="kb-home-head">
        <h2 className="kb-title">Kanban</h2>
        {boards.length > 0 && createForm}
      </header>
      {error && <p className="banner kb-banner" role="alert">{error}</p>}
      {!loaded && !error && <p className="kb-loading">Carregando boards…</p>}
      {loaded && boards.length === 0 && (
        <div className="kb-empty">
          <div className="kb-empty-art" aria-hidden>
            <span /><span /><span />
          </div>
          <h3>Um quadro para o que está em andamento</h3>
          <p>
            Um board organiza tarefas em colunas, como A fazer, Fazendo e Feito. Cada card é um arquivo
            de texto no seu vault, e você o move de coluna arrastando. Comece criando o primeiro.
          </p>
          {createForm}
        </div>
      )}
      {boards.length > 0 && (
        <ul className="kb-boards">
          {boards.map((b) => (
            <li key={b.path}>
              <button className="kb-board" onClick={() => void openBoard(b.path)}>
                <span className="kb-board-title">{b.title || b.path}</span>
                <span className="kb-board-path">{b.path}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
