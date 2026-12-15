// Seção "Terminal no servidor": uso/cota do /workspace e botão "Limpar workspace".
//
// Auto-contida (mesmo padrão das outras seções): busca ao montar. Se o plano do
// usuário não libera o terminal no servidor (`enabled: false`), só informa.

import { useCallback, useEffect, useState } from "react";

import { api } from "../../../api";
import { Button } from "../../Button";
import { ConfirmDialog, toast } from "../../ui";

type Usage = { enabled: boolean; used_mb: number; quota_mb: number };

export function TerminalWorkspaceSection() {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setUsage(await api<Usage>("GET", "/api/terminal/workspace"));
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function clear() {
    setBusy(true);
    try {
      await api("POST", "/api/terminal/workspace/clear");
      toast("Workspace limpo", "success");
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}
      <section className="settings-section">
        <h3>Terminal no servidor</h3>
        {usage && !usage.enabled && (
          <p className="muted settings-help">Seu grupo não tem o terminal no servidor liberado.</p>
        )}
        {usage?.enabled && (
          <>
            <p className="muted settings-help">
              Arquivos que o agente cria ao rodar comandos no servidor ficam no seu /workspace.
              Uso: <strong>{usage.used_mb} MB</strong>
              {usage.quota_mb > 0 ? <> de {usage.quota_mb} MB</> : <> (sem cota)</>}. Ao atingir a
              cota, novos comandos são recusados até você liberar espaço.
            </p>
            <Button variant="destructive" onClick={() => setConfirming(true)} disabled={busy}>
              Limpar workspace
            </Button>
          </>
        )}
      </section>
      <ConfirmDialog
        open={confirming}
        title="Limpar workspace?"
        message="Apaga TODOS os arquivos do seu /workspace no servidor e encerra o contêiner e os jobs em andamento. O vault não é afetado."
        confirmLabel="Limpar"
        destructive
        onConfirm={() => void clear()}
        onClose={() => setConfirming(false)}
      />
    </>
  );
}
