// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin settings search: filters tabs and fields (in the UI language) and
// jumps straight to the spot, scrolling to and highlighting the field. The "/" shortcut focuses the search.

import { useEffect, useMemo, useRef, useState } from "react";
import { shows } from "../../edition";
import { useT } from "../../i18n";
import { ADMIN_SEARCH_INDEX, norm, type AdminSearchEntry } from "./adminSearchIndex";

/** Scrolls to the field and flashes it; retries for ~2s because the section loads asynchronously. */
export function revealSetting(anchor: string) {
  let tries = 0;
  const go = () => {
    const el = document.querySelector<HTMLElement>(`[data-setting-id="${anchor}"]`);
    if (el) {
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.classList.add("admin-flash");
      window.setTimeout(() => el.classList.remove("admin-flash"), 1800);
    } else if (tries++ < 20) window.setTimeout(go, 100);
  };
  go();
}

export default function AdminSearch({ onPick }: { onPick: (e: AdminSearchEntry) => void }) {
  const { t } = useT();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  const results = useMemo(() => {
    const words = norm(q).split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    return ADMIN_SEARCH_INDEX.filter((e) => shows("admin", e.tab))
      .map((e) => {
        const label = norm(t(e.label));
        const hay = [label, norm(t(e.group)), e.parent ? norm(t(e.parent)) : "", e.kw ? norm(t(e.kw)) : "", norm(e.extra ?? "")].join(" ");
        if (!words.every((w) => hay.includes(w))) return null;
        return { e, score: words.every((w) => label.includes(w)) ? 0 : 1 };
      })
      .filter((x): x is { e: AdminSearchEntry; score: number } => x !== null)
      .sort((a, b) => a.score - b.score)
      .slice(0, 8)
      .map((x) => x.e);
  }, [q, t]);

  useEffect(() => setActive(0), [q]);
  useEffect(() => {
    const h = (ev: KeyboardEvent) => {
      const tag = (ev.target as HTMLElement | null)?.tagName;
      if (ev.key === "/" && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
        ev.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  const pick = (e: AdminSearchEntry) => { setQ(""); onPick(e); };

  return (
    <div className="admin-sfind">
      <input
        ref={input}
        type="search"
        value={q}
        placeholder={t("org.search.placeholder")}
        aria-label={t("org.search.placeholder")}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, results.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
          else if (e.key === "Enter" && results[active]) pick(results[active]);
          else if (e.key === "Escape") { setQ(""); input.current?.blur(); }
        }}
      />
      {q.trim() !== "" && (
        <ul className="admin-sfind-results" role="listbox">
          {results.length === 0 && <li className="admin-sfind-empty">{t("org.search.empty")}</li>}
          {results.map((r, i) => (
            <li key={`${r.tab}:${r.anchor ?? r.label}`} role="option" aria-selected={i === active}>
              <button type="button" className={i === active ? "active" : ""} onMouseEnter={() => setActive(i)} onClick={() => pick(r)}>
                <span>{t(r.label)}</span>
                <span className="admin-sfind-path">{t(r.group)}{r.parent ? ` › ${t(r.parent)}` : ""}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
