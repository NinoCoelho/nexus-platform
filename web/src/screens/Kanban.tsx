import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";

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

  const refreshBoards = useCallback(async () => {
    const data = await api<{ boards: { path: string; title: string }[] }>("GET", "/api/vault/kanban/boards");
    setBoards(data.boards ?? []);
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
    return (
      <div className="kanban-wrap">
        <div className="kanban-toolbar">
          <Button variant="ghost" size="compact" onClick={() => setBoard(null)}>← Boards</Button>
          <strong>{board.title}</strong>
          <Button variant="secondary" size="compact" onClick={() => setNewCard({ lane: board.lanes[0]?.id ?? "", title: "" })}>+ Card</Button>
        </div>
        {error && <p className="error" style={{ padding: "0 1rem" }}>{error}</p>}
        {newCard && (
          <div className="row" style={{ padding: "0.6rem 1rem" }}>
            <select value={newCard.lane} onChange={(e) => setNewCard({ ...newCard, lane: e.target.value })}>
              {board.lanes.map((l) => <option key={l.id} value={l.id}>{l.title}</option>)}
            </select>
            <Input placeholder="título do card" value={newCard.title} onChange={(e) => setNewCard({ ...newCard, title: e.target.value })} />
            <Button variant="primary" size="compact" onClick={() => void addCard()}>Criar</Button>
            <Button variant="ghost" size="compact" onClick={() => setNewCard(null)}>Cancelar</Button>
          </div>
        )}
        <div className="kanban-columns">
          {board.lanes.map((lane) => (
            <div
              key={lane.id}
              className={`kanban-col${dragOver === lane.id ? " drag-over" : ""}`}
              onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (dragOver !== lane.id) setDragOver(lane.id); }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(""); }}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver("");
                const id = e.dataTransfer.getData("text/plain");
                if (id && id !== `card:${lane.id}`) void moveCard(id, lane.id);
              }}
            >
              <h3>{lane.title} <span className="muted">({lane.cards.length})</span></h3>
              {lane.cards.map((card) => (
                <div
                  key={card.id}
                  className="kanban-card"
                  draggable
                  onDragStart={(e) => {
                    e.dataTransfer.setData("text/plain", card.id);
                    e.dataTransfer.effectAllowed = "move";
                  }}
                >
                  <div className="kanban-card-title">{card.title}</div>
                  {card.due && <div className="muted">due {card.due}</div>}
                  <div className="kanban-card-actions">
                    <select value="" onChange={(e) => { if (e.target.value) void moveCard(card.id, e.target.value); }} title="mover (acessível)">
                      <option value="">mover para…</option>
                      {board.lanes.filter((l) => l.id !== lane.id).map((l) => (
                        <option key={l.id} value={l.id}>{l.title}</option>
                      ))}
                    </select>
                    <Button variant="destructive" size="compact" onClick={() => void deleteCard(card.id)}>✕</Button>
                  </div>
                </div>
              ))}
              {lane.cards.length === 0 && <p className="muted">vazio — arraste um card aqui</p>}
            </div>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="placeholder" style={{ padding: "var(--space-6)", display: "flex", flexDirection: "column", gap: "var(--space-4)", alignItems: "flex-start" }}>
      <h2 style={{ margin: 0 }}>Kanban</h2>
      {error && <p className="error">{error}</p>}
      <div className="row" style={{ margin: "0.8rem 0" }}>
        <input placeholder="novo board (ex.: projetos/board.md)" value={newBoard} onChange={(e) => setNewBoard(e.target.value)} />
        <Button variant="primary" size="compact" onClick={() => void createBoard()}>Criar board</Button>
      </div>
      <ul>
        {boards.map((b) => (
          <li key={b.path}>
            <button className="link" onClick={() => void openBoard(b.path)}>{b.title || b.path}</button>
          </li>
        ))}
      </ul>
      {boards.length === 0 && <p className="muted">Nenhum board no vault — crie o primeiro acima.</p>}
    </div>
  );
}
