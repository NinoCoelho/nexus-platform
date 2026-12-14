import { useEffect, useRef, useState } from "react";
import { api } from "../../api";

type Hit = { path: string; type: string };

/** Fecha/abre o trecho selecionado com marcadores (negrito, itálico, código…). */
function wrap(v: string, a: number, b: number, pre: string, post = pre, ph = "texto") {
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

const ACTIONS: { label: string; title: string; run: (v: string, a: number, b: number) => { value: string; start: number; end: number } }[] = [
  { label: "H", title: "Título", run: (v, a, b) => prefix(v, a, b, "## ") },
  { label: "N", title: "Negrito", run: (v, a, b) => wrap(v, a, b, "**") },
  { label: "I", title: "Itálico", run: (v, a, b) => wrap(v, a, b, "*") },
  { label: "</>", title: "Código", run: (v, a, b) => wrap(v, a, b, "`") },
  { label: "Lista", title: "Lista", run: (v, a, b) => prefix(v, a, b, "- ") },
  { label: "Tarefa", title: "Lista de tarefas", run: (v, a, b) => prefix(v, a, b, "- [ ] ") },
  { label: "Citação", title: "Citação", run: (v, a, b) => prefix(v, a, b, "> ") },
  { label: "Link", title: "Link", run: (v, a, b) => { const r = wrap(v, a, b, "[", "](https://)", "texto"); return r; } },
  { label: "[[ ]]", title: "Link para outra nota", run: (v, a, b) => wrap(v, a, b, "[[", "]]", "nota") },
];

export default function MdEditor({
  value, onChange, label,
}: { value: string; onChange: (v: string) => void; label: string }) {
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

  function apply(fn: (typeof ACTIONS)[number]["run"]) {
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
      <div className="vault-mdbar" role="toolbar" aria-label="Formatação">
        {ACTIONS.map((a) => (
          <button key={a.label} type="button" className="vault-mdbtn" title={a.title} aria-label={a.title} onClick={() => apply(a.run)}>
            {a.label}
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
          <ul className="vault-suggest" role="listbox" aria-label="Notas">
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
