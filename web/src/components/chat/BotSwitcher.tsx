import { ChevronDown, MoreHorizontal, Plus } from "lucide-react";
import { Input } from "../Input";
import { IconByName, type BotItem } from "./bots";

type Props = {
  bots: BotItem[];
  filtered: BotItem[];
  selected: BotItem;
  working: boolean; // o bot aberto está respondendo
  open: boolean;
  setOpen: (v: boolean) => void;
  search: string;
  setSearch: (v: string) => void;
  contextMatches: Record<string, string>;
  onSelect: (id: string) => void;
  onMenu: (bot: BotItem, rect: DOMRect) => void;
  onNew: () => void;
};

/** Seletor de bot do cabeçalho: busca, lista com estado "trabalhando" e menu por bot. */
export function BotSwitcher(p: Props) {
  const { selected, open, setOpen, search, contextMatches } = p;
  const term = search.trim().toLowerCase();
  const icon = (bot: BotItem) => <IconByName name={bot.icon || "Sparkles"} size={16} color={bot.color || "#6d4acb"} />;
  return (
    <div className="bot-switch">
      <button
        className="bot-switch-btn"
        onClick={() => setOpen(!open)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title="Trocar de bot"
      >
        <span className={`bot-avatar ${p.working ? "working" : ""}`} style={{ color: selected.color || "var(--accent)" }}>
          {icon(selected)}
        </span>
        <span className="bot-switch-name">{selected.name}</span>
        {p.bots.some((b) => b.working && b.id !== selected.id) && <span className="bot-switch-dot" title="outro bot trabalhando" />}
        <ChevronDown size={15} />
      </button>
      {open && (
        <>
          <div className="bot-switch-scrim" onMouseDown={() => setOpen(false)} />
          <div className="bot-switch-pop">
            <Input
              autoFocus
              placeholder="buscar bot ou conversa…"
              value={search}
              onChange={(e) => p.setSearch(e.target.value)}
              onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
            />
            <div className="bot-list">
              {p.filtered.map((b) => (
                <div
                  key={b.id}
                  className={`bot-item ${b.id === selected.id ? "active" : ""}`}
                  onClick={() => { p.onSelect(b.id); setOpen(false); }}
                >
                  <span className={`bot-avatar ${b.working || (b.id === selected.id && p.working) ? "working" : ""}`} style={{ color: b.color || "var(--accent)" }}>
                    {icon(b)}
                  </span>
                  <span className="bot-item-meta">
                    <span className="bot-item-name">{b.name}</span>
                    <span className="bot-item-last">
                      {term && contextMatches[b.session_id]
                        ? `no contexto: ${contextMatches[b.session_id]}`
                        : b.lastMessage || "novo bot"}
                    </span>
                  </span>
                  <button
                    className="icon-btn bot-more"
                    title="menu do bot"
                    onClick={(e) => {
                      e.stopPropagation();
                      p.onMenu(b, (e.currentTarget as HTMLElement).getBoundingClientRect());
                    }}
                  >
                    <MoreHorizontal size={14} />
                  </button>
                </div>
              ))}
              {p.filtered.length === 0 && <p className="muted" style={{ padding: "var(--space-2)" }}>nenhum bot</p>}
            </div>
            <button className="bot-switch-new" onClick={() => { setOpen(false); p.onNew(); }}>
              <Plus size={15} /> Novo bot
            </button>
          </div>
        </>
      )}
    </div>
  );
}
