// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { errorMessage, fmtDateTime, hasKey, useT, type I18nKey } from "../../i18n";

type Commit = { sha: string; timestamp: number; message: string; action: string };
type Status = { enabled?: boolean };


/** File git history (opt-in in the engine): lists versions and undoes the last one. */
export default function HistoryPanel({
  open, path, onClose, onRestored,
}: { open: boolean; path: string; onClose: () => void; onRestored: () => void }) {
  const { t } = useT();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [commits, setCommits] = useState<Commit[]>([]);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setMsg("");
    try {
      const st = await api<Status>("GET", "/api/vault/history/status");
      setEnabled(Boolean(st.enabled));
      if (st.enabled) {
        const d = await api<{ commits?: Commit[] }>("GET", `/api/vault/history?path=${encodeURIComponent(path)}&limit=50`);
        setCommits(d.commits ?? []);
      }
    } catch (e) {
      setMsg(errorMessage(e));
    }
  }, [path]);
  useEffect(() => { if (open) void load(); }, [open, load]);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    try { await fn(); } catch (e) { setMsg(errorMessage(e)); } finally { setBusy(false); }
  }

  return (
    <Dialog open={open} title={t("vault.history.title")} onClose={onClose} wide
      actions={<Button variant="ghost" onClick={onClose}>{t("vault.history.close")}</Button>}>
      {enabled === false && (
        <>
          <p className="vault-move-hint">{t("vault.history.disabled")}</p>
          <Button variant="primary" disabled={busy} onClick={() => void run(async () => { await api("POST", "/api/vault/history/enable"); await load(); })}>
            {t("vault.history.enable")}
          </Button>
        </>
      )}
      {enabled && commits.length === 0 && <p className="vault-move-hint">{t("vault.history.none")}</p>}
      {enabled && commits.length > 0 && (
        <>
          <ul className="vault-history">
            {commits.map((c) => (
              <li key={c.sha}>
                <span className="vault-history-when">{fmtDateTime(c.timestamp * 1000)}</span>
                <span>{hasKey(`vault.history.action.${c.action}`) ? t(`vault.history.action.${c.action}` as I18nKey) : c.action}</span>
                <code>{c.sha.slice(0, 7)}</code>
              </li>
            ))}
          </ul>
          <Button variant="secondary" disabled={busy}
            onClick={() => void run(async () => {
              const r = await api<{ undone?: boolean; reason?: string }>("POST", "/api/vault/history/undo", { path });
              if (r.undone) { onRestored(); await load(); } else setMsg(r.reason || t("vault.history.nothingToUndo"));
            })}>
            {t("vault.history.undo")}
          </Button>
        </>
      )}
      {msg && <p className="vault-move-hint" role="alert">{msg}</p>}
    </Dialog>
  );
}
