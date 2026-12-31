// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Clock, X } from "lucide-react";
import type { QueuedItem } from "./chatUtils";
import { parseMode } from "./modes";
import { useT } from "../../i18n";
import { useConfirm } from "../../hooks/useConfirm";

/** Messages waiting for the next turn boundary (removable). */
export function QueueChips({ items, onRemove, runningMode }: {
  items: QueuedItem[]; onRemove: (qid: string) => void; runningMode?: string;
}) {
  const { t } = useT();
  const [confirm, confirmEl] = useConfirm();
  const remove = async (q: QueuedItem) => {
    const name = q.text.length > 60 ? `${q.text.slice(0, 60)}…` : q.text;
    if (!(await confirm({ title: t("chat.queue.remove"), message: t("chat.queue.removeConfirm", { name }), confirmLabel: t("chat.queue.remove") }))) return;
    onRemove(q.qid);
  };
  // the dialog stays mounted if the queue empties while it is open
  if (items.length === 0) return confirmEl;
  return (
    <div className="queue-chips" aria-label={t("chat.queue.label")}>
      {confirmEl}
      {items.map((q) => (
        <span key={q.qid} className="queue-chip" title={q.text}>
          <Clock size={12} />
          <span className="queue-chip-text">{q.text}</span>
          {runningMode && q.mode && q.mode !== runningMode && (
            <span className="queue-chip-mode">{t("chat.queue.nextMode", { mode: q.mode === "execute" ? t("chat.queue.modeExecute") : t(`chat.mode.${parseMode(q.mode)}`) })}</span>
          )}
          <button className="att-remove" aria-label={t("chat.queue.remove")} onClick={() => void remove(q)}>
            <X size={12} />
          </button>
        </span>
      ))}
    </div>
  );
}
