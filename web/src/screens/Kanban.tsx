import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { BoardView } from "../components/kanban/BoardView";
import { kanban, type BoardSummary } from "../components/kanban/api";
import { errorMessage, useT } from "../i18n";
import "../styles/kanban.css";

export default function Kanban() {
  const { t } = useT();
  const [boards, setBoards] = useState<BoardSummary[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [newBoard, setNewBoard] = useState("");
  const [loaded, setLoaded] = useState(false);

  const refreshBoards = useCallback(async () => {
    try {
      setBoards(await kanban.listBoards());
    } catch (e) { setError(errorMessage(e)); }
    finally { setLoaded(true); }
  }, []);
  useEffect(() => { void refreshBoards(); }, [refreshBoards]);

  async function createBoard() {
    const raw = newBoard.trim();
    if (!raw) return;
    setError("");
    try {
      const path = raw.endsWith(".md") ? raw : `${raw}.md`;
      await kanban.createBoard(path, path.split("/").pop()!.replace(/\.md$/, ""), [t("kanban.default.todo"), t("kanban.default.doing"), t("kanban.default.done")]);
      setNewBoard("");
      await refreshBoards();
      setOpen(path);
    } catch (e) { setError(errorMessage(e)); }
  }

  if (open) {
    return (
      <BoardView
        key={open}
        path={open}
        onBack={() => { setOpen(null); void refreshBoards(); }}
        onGone={() => { setOpen(null); void refreshBoards(); }}
        onMoved={(p) => { setOpen(p); void refreshBoards(); }}
      />
    );
  }

  const createForm = (
    <form className="kb-create" onSubmit={(e) => { e.preventDefault(); void createBoard(); }}>
      <Input aria-label={t("kanban.home.newAria")} placeholder={t("kanban.home.newPlaceholder")} value={newBoard} onChange={(e) => setNewBoard(e.target.value)} />
      <Button type="submit" variant="primary" size="compact" disabled={!newBoard.trim()}>{t("kanban.home.create")}</Button>
    </form>
  );

  return (
    <div className="kb kb-home">
      <header className="kb-home-head">
        <h2 className="kb-title">{t("kanban.title")}</h2>
        {boards.length > 0 && createForm}
      </header>
      {error && <p className="banner kb-banner" role="alert">{error}</p>}
      {!loaded && !error && <p className="kb-loading">{t("kanban.home.loading")}</p>}
      {loaded && boards.length === 0 && (
        <div className="kb-empty">
          <div className="kb-empty-art" aria-hidden>
            <span /><span /><span />
          </div>
          <h3>{t("kanban.home.emptyTitle")}</h3>
          <p>{t("kanban.home.emptyBody")}</p>
          {createForm}
        </div>
      )}
      {boards.length > 0 && (
        <ul className="kb-boards">
          {boards.map((b) => (
            <li key={b.path}>
              <button className="kb-board" onClick={() => setOpen(b.path)}>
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
