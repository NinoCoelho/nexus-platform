// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { useT } from "../../../i18n";
import { Dialog } from "../../ui";
import type { TriggerDef } from "../api";
import { iconFor } from "./FlowCanvas";
import "../../../styles/editor.css";

interface Props {
  open: boolean;
  triggerCatalog: Record<string, TriggerDef>;
  onPick: (type: string) => void;
  onClose: () => void;
}

/** Icon per trigger type (the server catalog does not provide one). */
const TRIGGER_ICON: Record<string, string> = {
  manual: "zap", api: "plug", webhook: "globe", cron: "clock", schedule: "clock",
  kanban: "kanban", vault: "folder", flow: "workflow", hook: "git-branch", satellite: "monitor", m365: "mail", google: "mail",
};

/** Search modal: what starts this workflow? Same interaction as the step picker. */
export function TriggerPicker({ open, triggerCatalog, onPick, onClose }: Props) {
  const { t } = useT();
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  useEffect(() => { if (open) { setQ(""); setIdx(0); } }, [open]);

  const rows = useMemo(() => {
    const s = q.trim().toLowerCase();
    return Object.entries(triggerCatalog)
      .filter(([k, d]) => !s || `${k} ${d.label} ${d.description}`.toLowerCase().includes(s))
      .map(([k, d]) => ({ k, d }));
  }, [triggerCatalog, q]);
  const pick = (i: number) => { const r = rows[i]; if (r) onPick(r.k); };

  return (
    <Dialog open={open} title={t("workflows.ed.trigPicker.title")} onClose={onClose} wide>
      <input autoFocus className="input" value={q} placeholder={t("workflows.ed.trigPicker.search")} aria-label={t("workflows.ed.trigPicker.search")}
        onChange={(e) => { setQ(e.target.value); setIdx(0); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(i + 1, rows.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); }
          else if (e.key === "Enter") { e.preventDefault(); pick(idx); }
        }} />
      <ul className="stp-list" role="listbox" aria-label={t("workflows.ed.trigPicker.title")}>
        {rows.map((r, i) => {
          const I = iconFor(TRIGGER_ICON[r.k] ?? "zap");
          return (
            <li key={r.k} role="option" aria-selected={i === idx} className={`stp-item ${i === idx ? "active" : ""}`}
              onMouseEnter={() => setIdx(i)} onClick={() => pick(i)}>
              <I size={16} aria-hidden />
              <span className="stp-text"><strong>{r.d.label}</strong>{r.d.description && <small>{r.d.description}</small>}</span>
            </li>
          );
        })}
        {rows.length === 0 && <li className="cbx-empty">{t("workflows.ed.noResults")}</li>}
      </ul>
    </Dialog>
  );
}
