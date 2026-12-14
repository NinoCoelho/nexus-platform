import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { Dialog } from "../ui";

type Commit = { sha: string; timestamp: number; message: string; action: string };
type Status = { enabled?: boolean };

const ACTION: Record<string, string> = {
  write: "edição", delete: "exclusão", move: "movida", undo: "desfeita", enable: "histórico ativado", other: "alteração",
};

/** Histórico git do arquivo (opt-in no engine): lista versões e desfaz a última. */
export default function HistoryPanel({
  open, path, onClose, onRestored,
}: { open: boolean; path: string; onClose: () => void; onRestored: () => void }) {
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
      setMsg(String(e));
    }
  }, [path]);
  useEffect(() => { if (open) void load(); }, [open, load]);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    try { await fn(); } catch (e) { setMsg(String(e)); } finally { setBusy(false); }
  }

  return (
    <Dialog open={open} title="Histórico de versões" onClose={onClose} wide
      actions={<Button variant="ghost" onClick={onClose}>Fechar</Button>}>
      {enabled === false && (
        <>
          <p className="vault-move-hint">O histórico de versões está desativado. Ao ativar, cada alteração no vault passa a ser registrada e pode ser desfeita.</p>
          <Button variant="primary" disabled={busy} onClick={() => void run(async () => { await api("POST", "/api/vault/history/enable"); await load(); })}>
            Ativar histórico
          </Button>
        </>
      )}
      {enabled && commits.length === 0 && <p className="vault-move-hint">Nenhuma versão registrada para este arquivo.</p>}
      {enabled && commits.length > 0 && (
        <>
          <ul className="vault-history">
            {commits.map((c) => (
              <li key={c.sha}>
                <span className="vault-history-when">{new Date(c.timestamp * 1000).toLocaleString("pt-BR")}</span>
                <span>{ACTION[c.action] ?? c.action}</span>
                <code>{c.sha.slice(0, 7)}</code>
              </li>
            ))}
          </ul>
          <Button variant="secondary" disabled={busy}
            onClick={() => void run(async () => {
              const r = await api<{ undone?: boolean; reason?: string }>("POST", "/api/vault/history/undo", { path });
              if (r.undone) { onRestored(); await load(); } else setMsg(r.reason || "Nada para desfazer.");
            })}>
            Desfazer a última alteração
          </Button>
        </>
      )}
      {msg && <p className="vault-move-hint" role="alert">{msg}</p>}
    </Dialog>
  );
}
