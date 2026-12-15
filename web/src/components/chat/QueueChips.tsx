import { Clock, X } from "lucide-react";
import type { QueuedItem } from "./chatUtils";
import { useT } from "../../i18n";

/** Mensagens aguardando a próxima fronteira do turno (removíveis). */
export function QueueChips({ items, onRemove }: { items: QueuedItem[]; onRemove: (qid: string) => void }) {
  const { t } = useT();
  if (items.length === 0) return null;
  return (
    <div className="queue-chips" aria-label={t("chat.queue.label")}>
      {items.map((q) => (
        <span key={q.qid} className="queue-chip" title={q.text}>
          <Clock size={12} />
          <span className="queue-chip-text">{q.text}</span>
          <button className="att-remove" aria-label={t("chat.queue.remove")} onClick={() => onRemove(q.qid)}>
            <X size={12} />
          </button>
        </span>
      ))}
    </div>
  );
}
