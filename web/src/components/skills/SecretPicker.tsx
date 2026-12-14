// Seletor de segredos: lista as credenciais do usuário para declarar
// `requires_keys` sem digitar o nome à mão (ou aceita um nome novo).

import { useEffect, useRef, useState } from "react";
import { KeyRound, Plus } from "lucide-react";

import { skillsApi, type Credential } from "./api";

export function SecretPicker({ taken, onPick }: { taken: string[]; onPick: (name: string) => void }) {
  const [creds, setCreds] = useState<Credential[]>([]);
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void skillsApi.credentials().then(setCreds).catch(() => setCreds([]));
  }, []);

  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);

  const term = q.trim();
  const free = creds.filter((c) => !taken.includes(c.name) && c.name.toLowerCase().includes(term.toLowerCase()));
  const canNew = term && !taken.includes(term) && !creds.some((c) => c.name === term);

  function pick(name: string) {
    onPick(name);
    setQ("");
    setOpen(false);
  }

  return (
    <div className="sk-picker" ref={box}>
      <input
        className="input"
        aria-label="Adicionar segredo"
        placeholder="Buscar credencial ou digitar nome…"
        value={q}
        onFocus={() => setOpen(true)}
        onChange={(e) => { setQ(e.target.value); setOpen(true); }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            if (free[0]) pick(free[0].name);
            else if (canNew) pick(term);
          } else if (e.key === "Escape") setOpen(false);
        }}
      />
      {open && (
        <div className="sk-picker-menu" role="listbox">
          {free.map((c) => (
            <button key={c.id} type="button" role="option" aria-selected={false} className="sk-picker-item" onMouseDown={(e) => { e.preventDefault(); pick(c.name); }}>
              <KeyRound size={13} aria-hidden /> <span className="mono">{c.name}</span>
              <span className="sk-picker-kind">{c.kind}</span>
            </button>
          ))}
          {canNew && (
            <button type="button" className="sk-picker-item" onMouseDown={(e) => { e.preventDefault(); pick(term); }}>
              <Plus size={13} aria-hidden /> usar <span className="mono">{term}</span> (ainda sem credencial)
            </button>
          )}
          {!free.length && !canNew && <p className="sk-picker-empty">Nenhuma credencial disponível.</p>}
        </div>
      )}
    </div>
  );
}
