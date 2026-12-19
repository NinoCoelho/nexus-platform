// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useRef, useState } from "react";
import { errorMessage, useT } from "../../i18n";
import { kanban, type Card, type RetryMode } from "./api";

/**
 * Card status badge. On `failed` it becomes a button: clicking opens a menu with
 * the manual retries ("continue" in the same session or "restart" from scratch).
 * On `running` with retries spent it shows "attempt k/N".
 */
export function CardStatusBadge({ card, boardPath, maxRetries, onChanged }: {
  card: Card;
  boardPath: string;
  maxRetries?: number;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  if (!card.status) return null;
  const label = t(`kanban.status.${card.status}`);

  if (card.status === "running") {
    const k = card.retries ?? 0;
    return (
      <span className="kbx-status running">
        {k > 0 ? t("kanban.status.retrying", { n: k, max: maxRetries ?? k }) : label}
      </span>
    );
  }
  if (card.status !== "failed") return <span className={`kbx-status ${card.status}`}>{label}</span>;

  const why = card.error ? t(`kanban.error.${card.error}`) : "";
  async function retry(mode: RetryMode) {
    setBusy(true); setErr("");
    try {
      await kanban.retryCard(boardPath, card.id, mode);
      setOpen(false);
      await onChanged();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="kbx-retry" ref={ref}>
      <button
        type="button"
        className="kbx-status failed kbx-retry-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        title={why ? `${label}: ${why}` : label}
        onClick={(e) => { e.stopPropagation(); setOpen((v) => !v); }}
      >
        ⚠ {label}
      </button>
      {open && (
        <div className="kbx-retry-menu" role="menu" onClick={(e) => e.stopPropagation()}>
          {why && <p className="kbx-retry-why">{why}</p>}
          {err && <p className="kbx-retry-why kbx-err" role="alert">{err}</p>}
          {card.session_id && (
            <button type="button" role="menuitem" disabled={busy} onClick={() => void retry("continue")}>
              ↻ {t("kanban.retry.continue")}
            </button>
          )}
          <button type="button" role="menuitem" disabled={busy} onClick={() => void retry("restart")}>
            ⟲ {t("kanban.retry.restart")}
          </button>
        </div>
      )}
    </span>
  );
}
