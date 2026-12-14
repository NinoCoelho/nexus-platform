import { useEffect, useState } from "react";
import { api, sseStream } from "../../api";
import { Button } from "../Button";
import { Textarea } from "../Input";
import { Dialog } from "../ui";

type Bot = { id: string; name: string; session_id: string };

/** Envia a nota para um bot: cria o turno no chat do bot citando o caminho da nota. */
export default function DispatchDialog({
  open, path, onClose, onSent,
}: { open: boolean; path: string; onClose: () => void; onSent: (sessionId: string | null) => void }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [botId, setBotId] = useState("main");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setErr("");
    api<Bot[]>("GET", "/api/bots")
      .then((l) => setBots(Array.isArray(l) ? l : []))
      .catch(() => setBots([]));
  }, [open]);

  async function send() {
    const bot = bots.find((b) => b.id === botId);
    if (!bot) { setErr("Escolha um bot."); return; }
    setBusy(true);
    setErr("");
    try {
      const message = `${note.trim() ? note.trim() + "\n\n" : ""}Nota do vault: ${path}\nLeia a nota com a ferramenta do vault antes de responder.`;
      // consome o stream em segundo plano: o turno continua no servidor
      void (async () => {
        try {
          for await (const _ of sseStream("POST", "/api/chat/stream", {
            message, surface: "web", project_id: bot.id, ...(bot.session_id ? { session_id: bot.session_id } : {}),
          })) { /* drena */ }
        } catch { /* a conversa mostra o estado real */ }
      })();
      onSent(bot.session_id || null);
      onClose();
      setNote("");
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} title="Enviar ao bot" onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" disabled={busy || !bots.length} onClick={() => void send()}>Enviar</Button>
        </>
      }>
      <p className="vault-move-hint">A nota <code>{path}</code> é enviada como mensagem na conversa do bot escolhido.</p>
      <label className="vault-field">
        <span>Bot</span>
        <select value={botId} onChange={(e) => setBotId(e.target.value)} aria-label="Bot">
          {bots.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </label>
      <label className="vault-field">
        <span>Instrução (opcional)</span>
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} placeholder="Ex.: resuma e liste os próximos passos" />
      </label>
      {err && <p className="vault-move-hint" role="alert">{err}</p>}
    </Dialog>
  );
}
