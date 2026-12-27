// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { isStandalone } from "../edition";
import "../styles/palette.css";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  MessageSquare, FolderOpen, CalendarDays, Columns3, Database, Brain, Lightbulb,
  ShieldCheck, Sun, Moon, Search, CornerDownLeft,
} from "lucide-react";
import { useT } from "../i18n";

type View = "loading" | "auth" | "chat" | "vault" | "calendar" | "kanban" | "apps" | "mente" | "suggestions" | "admin";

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
  const { t, lang } = useT();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const commands = useMemo<Command[]>(() => {
    const nav = (id: View, label: string, icon: React.ReactNode, keywords: string) => ({
      id: `nav:${id}`, label, icon, keywords, group: t("shell.palette.groupNav"), hint: t("shell.palette.hintGo"),
      run: () => setView(id),
    });
    const list: Command[] = [
      nav("chat", t("shell.nav.chat"), <MessageSquare size={15} />, t("shell.palette.kw.chat")),
      nav("vault", t("shell.nav.vault"), <FolderOpen size={15} />, t("shell.palette.kw.vault")),
      nav("calendar", t("shell.nav.calendar"), <CalendarDays size={15} />, t("shell.palette.kw.calendar")),
      nav("kanban", t("shell.nav.kanban"), <Columns3 size={15} />, t("shell.palette.kw.kanban")),
      nav("apps", t("shell.nav.apps"), <Database size={15} />, t("shell.palette.kw.apps")),
      nav("mente", t("shell.nav.mente"), <Brain size={15} />, t("shell.palette.kw.mente")),
      nav("suggestions", t("shell.nav.suggestions"), <Lightbulb size={15} />, t("shell.palette.kw.suggestions")),
    ];
    if (role === "master") {
      list.push(nav("admin", t(isStandalone() ? "shell.nav.system" : "shell.nav.admin"), <ShieldCheck size={15} />, t("shell.palette.kw.admin")));
    }
    list.push({
      id: "theme",
      group: t("shell.palette.groupPrefs"),
      label: theme === "dark" ? t("shell.palette.themeLight") : t("shell.palette.themeDark"),
      hint: t("shell.palette.hintToggle"),
      icon: theme === "dark" ? <Sun size={15} /> : <Moon size={15} />,
      keywords: t("shell.palette.kw.theme"),
      run: toggleTheme,
    });
    return list;
  }, [role, theme, setView, toggleTheme, t, lang]);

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
      <div className="palette" role="dialog" aria-label={t("shell.palette.dialog")}>
        <div className="palette-input">
          <Search size={15} />
          <input
            ref={inputRef}
            value={query}
            placeholder={t("shell.palette.placeholder")}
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
          {filtered.length === 0 && <p className="palette-empty">{t("shell.palette.empty")}</p>}
        </div>
        <div className="palette-foot" aria-hidden="true">
          <span><kbd>↑</kbd><kbd>↓</kbd> {t("shell.palette.navigate")}</span>
          <span><kbd>↵</kbd> {t("shell.palette.open")}</span>
          <span><kbd>esc</kbd> {t("shell.palette.close")}</span>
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
