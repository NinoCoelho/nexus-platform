import "../styles/palette.css";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  MessageSquare, FolderOpen, CalendarDays, Columns3, Database, Brain,
  ShieldCheck, Sun, Moon, Search, CornerDownLeft,
} from "lucide-react";

type View = "loading" | "auth" | "chat" | "vault" | "calendar" | "kanban" | "apps" | "mente" | "admin";

type Command = {
  id: string;
  label: string;
  hint?: string;
  icon: React.ReactNode;
  keywords?: string;
  group: string;
  run: () => void;
};

export function CommandPalette({
  open,
  onClose,
  setView,
  role,
  toggleTheme,
  theme,
}: {
  open: boolean;
  onClose: () => void;
  setView: (v: View) => void;
  role?: string;
  toggleTheme: () => void;
  theme: "light" | "dark";
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const commands = useMemo<Command[]>(() => {
    const nav = (id: View, label: string, icon: React.ReactNode, keywords: string) => ({
      id: `nav:${id}`, label, icon, keywords, group: "Navegar", hint: "ir para",
      run: () => setView(id),
    });
    const list: Command[] = [
      nav("chat", "Chat", <MessageSquare size={15} />, "bots conversa mensagens"),
      nav("vault", "Vault", <FolderOpen size={15} />, "notas arquivos markdown"),
      nav("calendar", "Calendário", <CalendarDays size={15} />, "agenda eventos"),
      nav("kanban", "Kanban", <Columns3 size={15} />, "boards tarefas"),
      nav("apps", "Apps", <Database size={15} />, "dados tabelas duckdb"),
      nav("mente", "Cérebro", <Brain size={15} />, "grafo conhecimento heartbeat sonhos dream push"),
    ];
    if (role === "master") {
      list.push(nav("admin", "Admin", <ShieldCheck size={15} />, "usuários planos convites credenciais"));
    }
    list.push({
      id: "theme",
      group: "Preferências",
      label: theme === "dark" ? "Tema claro" : "Tema escuro",
      hint: "alternar",
      icon: theme === "dark" ? <Sun size={15} /> : <Moon size={15} />,
      keywords: "tema dark light claro escuro",
      run: toggleTheme,
    });
    return list;
  }, [role, theme, setView, toggleTheme]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (c) => c.label.toLowerCase().includes(q) || (c.keywords ?? "").includes(q),
    );
  }, [commands, query]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActive(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  useEffect(() => { setActive(0); }, [query]);

  useEffect(() => {
    listRef.current?.querySelector('[data-active="1"]')?.scrollIntoView({ block: "nearest" });
  }, [active, filtered.length]);

  if (!open) return null;

  const commit = (c: Command | undefined) => {
    if (!c) return;
    c.run();
    onClose();
  };

  return (
    <div className="palette-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-label="Paleta de comandos">
        <div className="palette-input">
          <Search size={15} />
          <input
            ref={inputRef}
            value={query}
            placeholder="Para onde vamos?"
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, filtered.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
              else if (e.key === "Enter") { e.preventDefault(); commit(filtered[active]); }
              else if (e.key === "Escape") { e.preventDefault(); onClose(); }
            }}
          />
          <kbd>esc</kbd>
        </div>
        <div className="palette-list" ref={listRef}>
          {filtered.map((c, i) => (
            <Fragment key={c.id}>
              {c.group !== filtered[i - 1]?.group && <div className="palette-group" role="presentation">{c.group}</div>}
            <button
              data-active={i === active ? "1" : "0"}
              className="palette-item"
              onMouseEnter={() => setActive(i)}
              onClick={() => commit(c)}
            >
              <span className="palette-icon">{c.icon}</span>
              <span className="palette-label">{c.label}</span>
              {c.hint && <span className="palette-hint">{c.hint}</span>}
              {i === active && <CornerDownLeft size={13} className="palette-enter" />}
            </button>
            </Fragment>
          ))}
          {filtered.length === 0 && <p className="palette-empty">nada encontrado</p>}
        </div>
        <div className="palette-foot" aria-hidden="true">
          <span><kbd>↑</kbd><kbd>↓</kbd> navegar</span>
          <span><kbd>↵</kbd> abrir</span>
          <span><kbd>esc</kbd> fechar</span>
        </div>
      </div>
    </div>
  );
}

/** Atalho global ⌘K / Ctrl+K. */
export function useCommandPaletteShortcut(onOpen: () => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        onOpen();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onOpen]);
}
