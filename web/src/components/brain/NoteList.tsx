// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Pin, Trash2, ExternalLink, Sparkles } from "lucide-react";
import { Input } from "../Input";
import { ConfirmDialog, EmptyState, toast } from "../ui";
import { errMsg, fmtWhen } from "../mind/http";
import { brainApi, type BrainNote } from "./api";
import { useT } from "../../i18n";

/** Lista de notas de memória (e insights derivados). Usada por "Hoje" e "Memórias". */
export default function NoteList({
  kind, searchable, onChanged, onOpenInVault, reloadKey,
}: {
  kind?: "memory" | "insight";
  searchable?: boolean;
  onChanged?: () => void;
  onOpenInVault?: (path: string) => void;
  reloadKey?: number;
}) {
  const { t } = useT();
  const [items, setItems] = useState<BrainNote[] | null>(null);
  const [q, setQ] = useState("");
  const [forgetting, setForgetting] = useState<BrainNote | null>(null);

  const load = useCallback(() => {
    brainApi.feed(searchable ? 200 : 40, kind)
      .then((r) => setItems(r.items))
      .catch((e) => { setItems([]); toast(errMsg(e), "error"); });
  }, [kind, searchable]);
  useEffect(load, [load, reloadKey]);

  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    const list = (items ?? []).filter((n) => !s || `${n.title} ${n.preview} ${n.tags.join(" ")}`.toLowerCase().includes(s));
    return [...list].sort((a, b) => Number(b.pinned) - Number(a.pinned));
  }, [items, q]);

  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); load(); onChanged?.(); } catch (e) { toast(errMsg(e), "error"); }
  };

  if (items === null) return <p className="ax-note ax-loading">{t("mind.loading")}</p>;
  return (
    <div className="bn-wrap">
      {searchable && (
        <Input aria-label={t("brain.search.aria")} placeholder={t("brain.search.placeholder")} value={q} onChange={(e) => setQ(e.target.value)} />
      )}
      {shown.length === 0 ? (
        <EmptyState message={t(kind === "memory" ? "brain.empty.memories" : "brain.empty.feed")} />
      ) : (
        <ul className="bn-list">
          {shown.map((n) => (
            <li key={n.key} className={`bn-card ${n.pinned ? "pinned" : ""}`}>
              <div className="bn-top">
                {n.kind === "insight" && <span className="bn-badge"><Sparkles size={12} /> {t("brain.insight")}</span>}
                <h4 className="bn-title">{n.title}</h4>
                <span className="bn-when">{fmtWhen(n.ts)}</span>
              </div>
              <p className="bn-preview">{n.preview}</p>
              <div className="bn-foot">
                <span className="bn-tags">{n.tags.map((tg) => <i key={tg} className="bn-tag">#{tg}</i>)}</span>
                <span className="bn-actions">
                  <button className={`bn-btn ${n.pinned ? "on" : ""}`} title={t(n.pinned ? "brain.unpin" : "brain.pin")} aria-label={t(n.pinned ? "brain.unpin" : "brain.pin")}
                    onClick={() => void act(() => brainApi.pin(n.key, !n.pinned))}><Pin size={14} /></button>
                  <button className="bn-btn" title={t("brain.open")} aria-label={t("brain.open")} onClick={() => onOpenInVault?.(n.source_path)}><ExternalLink size={14} /></button>
                  <button className="bn-btn" title={t("brain.forget")} aria-label={t("brain.forget")} onClick={() => setForgetting(n)}><Trash2 size={14} /></button>
                </span>
              </div>
            </li>
          ))}
        </ul>
      )}
      <ConfirmDialog
        open={forgetting !== null}
        title={t("brain.forget.title")}
        message={t("brain.forget.message", { title: forgetting?.title ?? "" })}
        confirmLabel={t("brain.forget")}
        destructive
        onConfirm={() => { const n = forgetting; setForgetting(null); if (n) void act(() => brainApi.forget(n.key)); }}
        onClose={() => setForgetting(null)}
      />
    </div>
  );
}
