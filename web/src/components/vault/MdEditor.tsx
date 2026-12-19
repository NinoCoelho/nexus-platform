// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { t, useT, type I18nKey } from "../../i18n";

type Hit = { path: string; type: string };

/** Fecha/abre o trecho selecionado com marcadores (negrito, itálico, código…). */
function wrap(v: string, a: number, b: number, pre: string, post = pre, ph = t("vault.md.placeholderText")) {
  const sel = v.slice(a, b) || ph;
  return { value: v.slice(0, a) + pre + sel + post + v.slice(b), start: a + pre.length, end: a + pre.length + sel.length };
}
/** Prefixa cada linha da seleção (títulos, listas, citação). */
function prefix(v: string, a: number, b: number, mark: string) {
  const s = v.lastIndexOf("\n", a - 1) + 1;
  const eIdx = v.indexOf("\n", b);
  const e = eIdx === -1 ? v.length : eIdx;
  const block = v.slice(s, e).split("\n").map((l) => mark + l).join("\n");
  return { value: v.slice(0, s) + block + v.slice(e), start: a + mark.length, end: b + block.length - (e - s) };
}

type MdAction = { id: string; label?: I18nKey; literal?: string; title: I18nKey; run: (v: string, a: number, b: number) => { value: string; start: number; end: number } };
const ACTIONS: MdAction[] = [
  { id: "heading", label: "vault.md.heading.label", title: "vault.md.heading.title", run: (v, a, b) => prefix(v, a, b, "## ") },
  { id: "bold", label: "vault.md.bold.label", title: "vault.md.bold.title", run: (v, a, b) => wrap(v, a, b, "**") },
  { id: "italic", label: "vault.md.italic.label", title: "vault.md.italic.title", run: (v, a, b) => wrap(v, a, b, "*") },
  { id: "code", literal: "</>", title: "vault.md.code.title", run: (v, a, b) => wrap(v, a, b, "`") },
  { id: "list", label: "vault.md.list.label", title: "vault.md.list.title", run: (v, a, b) => prefix(v, a, b, "- ") },
  { id: "task", label: "vault.md.task.label", title: "vault.md.task.title", run: (v, a, b) => prefix(v, a, b, "- [ ] ") },
  { id: "quote", label: "vault.md.quote.label", title: "vault.md.quote.title", run: (v, a, b) => prefix(v, a, b, "> ") },
  { id: "link", label: "vault.md.link.label", title: "vault.md.link.title", run: (v, a, b) => wrap(v, a, b, "[", "](https://)") },
  { id: "wiki", literal: "[[ ]]", title: "vault.md.wiki.title", run: (v, a, b) => wrap(v, a, b, "[[", "]]", t("vault.md.placeholderNote")) },
];

export default function MdEditor({
  value, onChange, label,
}: { value: string; onChange: (v: string) => void; label: string }) {
  const { t } = useT();
  const ref = useRef<HTMLTextAreaElement>(null);
  const [hits, setHits] = useState<Hit[]>([]);
  const [active, setActive] = useState(0);
  const [query, setQuery] = useState<{ from: number; q: string } | null>(null);
  const pending = useRef<[number, number] | null>(null);

  useEffect(() => {
    if (pending.current && ref.current) {
      ref.current.focus();
      ref.current.setSelectionRange(...pending.current);
      pending.current = null;
    }
  });

  useEffect(() => {
    if (!query) { setHits([]); return; }
    let alive = true;
    const t = setTimeout(() => {
      api<{ results: Hit[] }>("GET", `/api/vault/mention?q=${encodeURIComponent(query.q)}&limit=8`)
        .then((d) => { if (alive) { setHits((d.results ?? []).filter((h) => h.type === "file")); setActive(0); } })
        .catch(() => { if (alive) setHits([]); });
    }, 120);
    return () => { alive = false; clearTimeout(t); };
  }, [query]);

  function detect(v: string, caret: number) {
    const before = v.slice(0, caret);
    const m = /\[\[([^\]\n|]*)$/.exec(before);
    setQuery(m ? { from: caret - m[1].length, q: m[1] } : null);
  }

  function apply(fn: MdAction["run"]) {
    const el = ref.current;
    if (!el) return;
    const r = fn(value, el.selectionStart, el.selectionEnd);
    pending.current = [r.start, r.end];
    onChange(r.value);
  }

  function pick(h: Hit) {
    const el = ref.current;
    if (!el || !query) return;
    const target = h.path.replace(/\.md$/i, "");
    const caret = el.selectionStart;
    const after = value.slice(caret).startsWith("]]") ? "" : "]]";
    const next = value.slice(0, query.from) + target + after + value.slice(caret);
    const pos = query.from + target.length + 2;
    pending.current = [pos, pos];
    setQuery(null);
    onChange(next);
  }

  return (
    <div className="vault-mdeditor">
      <div className="vault-mdbar" role="toolbar" aria-label={t("vault.md.toolbar")}>
        {ACTIONS.map((a) => (
          <button key={a.id} type="button" className="vault-mdbtn" title={t(a.title)} aria-label={t(a.title)} onClick={() => apply(a.run)}>
            {a.label ? t(a.label) : a.literal}
          </button>
        ))}
      </div>
      <div className="vault-mdwrap">
        <textarea
          ref={ref}
          className="vault-editor"
          aria-label={label}
          value={value}
          spellCheck={false}
          onChange={(e) => { onChange(e.target.value); detect(e.target.value, e.target.selectionStart); }}
          onClick={(e) => detect(value, e.currentTarget.selectionStart)}
          onKeyDown={(e) => {
            if (!hits.length || !query) return;
            if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => (i + 1) % hits.length); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => (i - 1 + hits.length) % hits.length); }
            else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(hits[active]); }
            else if (e.key === "Escape") { e.preventDefault(); setQuery(null); }
          }}
        />
        {query && hits.length > 0 && (
          <ul className="vault-suggest" role="listbox" aria-label={t("vault.md.suggestAria")}>
            {hits.map((h, i) => (
              <li key={h.path} role="option" aria-selected={i === active}>
                <button type="button" className={i === active ? "active" : ""} onMouseDown={(e) => { e.preventDefault(); pick(h); }}>
                  {h.path}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
