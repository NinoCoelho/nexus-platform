// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { Clock, X } from "lucide-react";
import type { QueuedItem } from "./chatUtils";
import { parseMode } from "./modes";
import { useT } from "../../i18n";

/** Mensagens aguardando a próxima fronteira do turno (removíveis). */
export function QueueChips({ items, onRemove, runningMode }: {
  items: QueuedItem[]; onRemove: (qid: string) => void; runningMode?: string;
}) {
  const { t } = useT();
  if (items.length === 0) return null;
  return (
    <div className="queue-chips" aria-label={t("chat.queue.label")}>
      {items.map((q) => (
        <span key={q.qid} className="queue-chip" title={q.text}>
          <Clock size={12} />
          <span className="queue-chip-text">{q.text}</span>
          {runningMode && q.mode && q.mode !== runningMode && (
            <span className="queue-chip-mode">{t("chat.queue.nextMode", { mode: q.mode === "execute" ? t("chat.queue.modeExecute") : t(`chat.mode.${parseMode(q.mode)}`) })}</span>
          )}
          <button className="att-remove" aria-label={t("chat.queue.remove")} onClick={() => onRemove(q.qid)}>
            <X size={12} />
          </button>
        </span>
      ))}
    </div>
  );
}
