// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Secrets picker: lists the user's credentials to declare
// `requires_keys` without typing the name by hand (or accepts a new name).

import { useEffect, useRef, useState } from "react";
import { KeyRound, Plus } from "lucide-react";

import { useT } from "../../i18n";
import { skillsApi, type Credential } from "./api";

export function SecretPicker({ taken, onPick }: { taken: string[]; onPick: (name: string) => void }) {
  const { t } = useT();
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

  // the name goes in a <span>: splits the sentence at the placeholder point (translation may reorder)
  const useNew = t("skills.picker.useNew", { name: "\u0000" }).split("\u0000");

  function pick(name: string) {
    onPick(name);
    setQ("");
    setOpen(false);
  }

  return (
    <div className="sk-picker" ref={box}>
      <input
        className="input"
        aria-label={t("skills.picker.aria")}
        placeholder={t("skills.picker.placeholder")}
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
              <Plus size={13} aria-hidden /> {useNew[0]}<span className="mono">{term}</span>{useNew[1]}
            </button>
          )}
          {!free.length && !canNew && <p className="sk-picker-empty">{t("skills.picker.empty")}</p>}
        </div>
      )}
    </div>
  );
}
