// Histórico do vault (git local opt-in): ativar/desativar e status.

import { useEffect, useState } from "react";

import { api } from "../../../api";
import { Button } from "../../Button";
import { SectionFrame } from "../common";

interface HistoryStatus {
  enabled: boolean;
  repo_exists: boolean;
  git_available: boolean;
  commit_count: number;
  last_commit: { sha: string; timestamp: string | number; message: string } | null;
}

export function VaultHistorySection() {
  const [st, setSt] = useState<HistoryStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<HistoryStatus>("GET", "/api/vault/history/status").then(setSt).catch((e) => setError(String(e)));
  }, []);

  async function toggle() {
    if (!st) return;
    setBusy(true);
    setError("");
    try {
      await api("POST", `/api/vault/history/${st.enabled ? "disable" : "enable"}`);
      setSt(await api<HistoryStatus>("GET", "/api/vault/history/status"));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionFrame
      title="Histórico do vault"
      help="Registra cada alteração do vault em um repositório git local, permitindo ver versões anteriores e desfazer. Desativar mantém o repositório existente."
      error={error}
    >
      {st && (
        <>
          {!st.git_available && <div className="banner">git não está disponível no servidor.</div>}
          <dl className="set-kv">
            <dt>Estado</dt><dd>{st.enabled ? "ativo" : "desativado"}</dd>
            <dt>Versões</dt><dd>{st.commit_count}</dd>
            {st.last_commit && (<><dt>Última</dt><dd>{st.last_commit.message}</dd></>)}
          </dl>
          <div className="set-actions">
            <Button variant={st.enabled ? "secondary" : "primary"} size="compact" onClick={() => void toggle()} disabled={busy || !st.git_available}>
              {st.enabled ? "Desativar histórico" : "Ativar histórico"}
            </Button>
          </div>
        </>
      )}
      {!st && !error && <p className="muted">carregando…</p>}
    </SectionFrame>
  );
}
