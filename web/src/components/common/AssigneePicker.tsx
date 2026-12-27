// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Assignee picker for cards and calendar events: autocomplete that ONLY offers who can really be
// assigned — people with editor access to the file's shared folder (the gateway applies the same
// rule on save) and the user's own bots. Free text is not accepted; entries are an e-mail
// (person) or "bot:<handle>" (bot).
import { isStandalone } from "../../edition";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import { api } from "../../api";
import { useT } from "../../i18n";
import { IconByName, type BotItem } from "../chat/bots";
import "./assignee-picker.css";

export const BOT_PREFIX = "bot:";
export const isBotEntry = (a: string) => a.toLowerCase().startsWith(BOT_PREFIX);
export const botHandle = (a: string) => a.slice(BOT_PREFIX.length).replace(/^@/, "").toLowerCase();
/** Short label for a chip: `@handle` for bots, the e-mail's local part for people. */
export const assigneeLabel = (a: string) => (isBotEntry(a) ? `@${botHandle(a)}` : a.includes("@") ? a.split("@")[0] : a);

interface Person { email: string; display_name: string; role: string }
type Option = { key: string; entry: string; label: string; hint: string; bot?: BotItem };

interface Props {
  value: string[];
  onChange: (next: string[]) => void;
  /** Vault path of the card's board / event's calendar: decides which people are offered. */
  path: string;
  /** Allow at most this many bots (calendar events run a single bot). */
  maxBots?: number;
  label?: string;
}

export function AssigneePicker({ value, onChange, path, maxBots, label }: Props) {
  const { t } = useT();
  const listId = useId();
  const [bots, setBots] = useState<BotItem[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [cursor, setCursor] = useState(0);
  const seq = useRef(0);

  useEffect(() => {
    void api<BotItem[]>("GET", "/api/bots").then((l) => setBots(Array.isArray(l) ? l.filter((b) => b.handle) : [])).catch(() => setBots([]));
  }, []);

  // People: refetch (debounced) as the query or the file changes; a stale answer never wins.
  useEffect(() => {
    if (isStandalone()) return; // nobody else here: bots only
    const mine = ++seq.current;
    const h = window.setTimeout(() => {
      const url = `/api/shared-assignable?path=${encodeURIComponent(path)}&q=${encodeURIComponent(q.trim())}`;
      void api<{ users: Person[] }>("GET", url)
        .then((r) => { if (mine === seq.current) setPeople(r.users ?? []); })
        .catch(() => { if (mine === seq.current) setPeople([]); });
    }, 180);
    return () => window.clearTimeout(h);
  }, [path, q]);

  const taken = useMemo(() => new Set(value.map((v) => v.toLowerCase())), [value]);
  const botCount = value.filter(isBotEntry).length;
  const botsFull = maxBots !== undefined && botCount >= maxBots;

  const options: Option[] = useMemo(() => {
    const needle = q.trim().toLowerCase().replace(/^@/, "");
    const out: Option[] = [];
    for (const p of people) {
      if (taken.has(p.email.toLowerCase())) continue;
      out.push({ key: `u:${p.email}`, entry: p.email.toLowerCase(), label: p.display_name || p.email, hint: p.email });
    }
    if (!botsFull) {
      for (const b of bots) {
        const entry = `${BOT_PREFIX}${b.handle.toLowerCase()}`;
        if (taken.has(entry)) continue;
        if (needle && !b.handle.toLowerCase().includes(needle) && !b.name.toLowerCase().includes(needle)) continue;
        out.push({ key: `b:${b.handle}`, entry, label: b.name, hint: `@${b.handle}`, bot: b });
      }
    }
    return out;
  }, [people, bots, taken, q, botsFull]);

  useEffect(() => { setCursor(0); }, [q, options.length]);

  const add = (o: Option) => { onChange([...value, o.entry]); setQ(""); setOpen(false); };
  const remove = (entry: string) => onChange(value.filter((v) => v !== entry));

  function onKey(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setCursor((c) => Math.min(c + 1, options.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => Math.max(c - 1, 0)); }
    else if (e.key === "Enter") { if (open && options[cursor]) { e.preventDefault(); add(options[cursor]); } }
    else if (e.key === "Escape") { if (open) { e.stopPropagation(); setOpen(false); } }
    else if (e.key === "Backspace" && !q && value.length) { remove(value[value.length - 1]); }
  }

  return (
    <div className="asp">
      <div className="asp-box">
        {value.map((a) => {
          const bot = isBotEntry(a) ? bots.find((b) => b.handle.toLowerCase() === botHandle(a)) : undefined;
          return (
            <span key={a} className={`asp-chip${isBotEntry(a) ? " is-bot" : ""}`} title={a}>
              {bot && <IconByName name={bot.icon} size={12} color={bot.color} />}
              {assigneeLabel(a)}
              <button type="button" className="asp-x" aria-label={t("kanban.assignee.remove", { name: assigneeLabel(a) })} onClick={() => remove(a)}><X size={12} /></button>
            </span>
          );
        })}
        <input
          className="asp-input"
          role="combobox"
          aria-label={label ?? t("kanban.card.assignees")}
          aria-expanded={open}
          aria-controls={listId}
          value={q}
          placeholder={value.length ? "" : t("kanban.assignee.placeholder")}
          onChange={(e) => { setQ(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          onBlur={() => window.setTimeout(() => setOpen(false), 120)}
          onKeyDown={onKey}
        />
      </div>
      {open && (
        <ul id={listId} className="asp-list" role="listbox">
          {options.length === 0 && <li className="asp-empty">{t("kanban.assignee.none")}</li>}
          {options.map((o, i) => (
            <li key={o.key} role="option" aria-selected={i === cursor} className={`asp-opt${i === cursor ? " is-active" : ""}`}
              onMouseDown={(e) => { e.preventDefault(); add(o); }} onMouseEnter={() => setCursor(i)}>
              {o.bot ? <IconByName name={o.bot.icon} size={14} color={o.bot.color} /> : <span className="asp-dot" />}
              <span className="asp-name">{o.label}</span>
              <span className="asp-hint">{o.hint}</span>
              <span className="asp-kind">{o.bot ? t("kanban.assignee.bot") : t("kanban.assignee.person")}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
