// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Controle compacto de raciocínio do composer: Auto · Desligado · Baixo ·
// Médio · Alto · Máximo. Fica quieto (só o ícone) em "Auto" e some quando o
// modelo escolhido é conhecido por não suportar raciocínio (catálogo anuncia
// reasoning_levels vazio). Sem essa informação, aparece sempre.

import { useEffect, useRef, useState } from "react";
import { Brain } from "lucide-react";
import { loadModelCatalogOnce, reasoningChoices, type ReasoningChoice } from "../../apiRouting";
import { useT } from "../../i18n";
import "../../styles/models.css";

export function ReasoningPicker({
  value,
  onChange,
  model,
}: {
  value: ReasoningChoice;
  onChange: (v: ReasoningChoice) => void;
  /** Valor do ModelPicker ("auto" | "strategy:<id>" | nome real). */
  model: string;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [unsupported, setUnsupported] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    if (model === "auto" || model.startsWith("strategy:")) {
      setUnsupported(false);
      return;
    }
    void loadModelCatalogOnce().then((models) => {
      if (!alive) return;
      const m = models.find((x) => x.name === model);
      setUnsupported(Array.isArray(m?.reasoning_levels) && m.reasoning_levels.length === 0);
    });
    return () => { alive = false; };
  }, [model]);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (unsupported) return null;
  const choices = reasoningChoices();
  const current = choices.find((c) => c.id === value) ?? choices[0];

  return (
    <div className="model-picker reasoning-picker" ref={rootRef}>
      <button
        type="button"
        className={`model-picker-btn reasoning-picker-btn ${value !== "auto" ? "set" : ""}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("chat.rp.ariaLabel", { label: current.label })}
        title={t("chat.rp.title", { label: current.label })}
        onClick={() => setOpen(!open)}
      >
        <Brain size={14} aria-hidden />
        {value !== "auto" && <span>{current.label}</span>}
      </button>
      {open && (
        <div className="menu model-picker-menu reasoning-picker-menu" role="menu" aria-label={t("chat.reasoning")}>
          {choices.map((c) => (
            <button
              key={c.id}
              type="button"
              role="menuitemradio"
              aria-checked={value === c.id}
              className="menu-item"
              onClick={() => { onChange(c.id); setOpen(false); }}
            >
              <span className="model-picker-check" aria-hidden>{value === c.id ? "✓" : ""}</span>
              {c.label}
              {c.id === "auto" && <span className="model-picker-tag">{t("chat.rp.default")}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
