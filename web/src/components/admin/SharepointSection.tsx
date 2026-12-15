// SharePoint como RAG: configuração do conector Graph (app-only), status da
// sincronização incremental e ação "sincronizar agora". Permission trimming é
// aplicado na consulta — esta tela só administra a fonte.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { Button } from "../Button";
import { Skeleton, toast } from "../ui";

type Sp = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  secret_configured: boolean;
  sites: string[];
  libraries: string[];
  sync_minutes: number;
  acl_refresh_minutes: number;
  acl_max_age_hours: number;
  max_file_mb: number;
};
type Drive = { drive_id: string; site: string; library: string; docs: number; last_sync_at: string | null };
type Sync = { status: string; running: boolean; started_at: string | null; finished_at: string | null; error: string; stats: Record<string, number> };
type Status = { sync: Sync; drives: Drive[]; docs: number };

const STAT_LABELS: Record<string, string> = {
  indexed: "indexados", removed: "removidos", unchanged: "sem mudança", skipped: "ignorados",
  acl_unresolved: "sem ACL (invisíveis)", acl_refreshed: "ACL relida", errors: "erros", drives: "bibliotecas",
};

export default function SharepointSection() {
  const [cfg, setCfg] = useState<Sp | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [sites, setSites] = useState("");
  const [libs, setLibs] = useState("");
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const d = await api<{ sharepoint: Sp }>("GET", "/admin/identity");
      setCfg(d.sharepoint);
      setSites(d.sharepoint.sites.join("\n"));
      setLibs(d.sharepoint.libraries.join(", "));
      setStatus(await api<Status>("GET", "/admin/sharepoint/status"));
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  // enquanto roda, acompanha o status
  useEffect(() => {
    if (!status?.sync.running) return;
    const t = setInterval(() => {
      api<Status>("GET", "/admin/sharepoint/status").then(setStatus).catch(() => undefined);
    }, 3000);
    return () => clearInterval(t);
  }, [status?.sync.running]);

  async function save() {
    if (!cfg) return;
    try {
      await api("PUT", "/admin/identity/sharepoint", {
        enabled: cfg.enabled,
        tenant: cfg.tenant,
        client_id: cfg.client_id,
        sites: sites.split("\n").map((s) => s.trim()).filter(Boolean),
        libraries: libs.split(",").map((s) => s.trim()).filter(Boolean),
        sync_minutes: cfg.sync_minutes,
        acl_refresh_minutes: cfg.acl_refresh_minutes,
        acl_max_age_hours: cfg.acl_max_age_hours,
        max_file_mb: cfg.max_file_mb,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast("Configuração do SharePoint salva");
      void refresh();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function syncNow() {
    try {
      await api("POST", "/admin/sharepoint/sync");
      toast("Sincronização iniciada");
      setTimeout(() => void refresh(), 1200);
    } catch (e) {
      toast(String(e), "error");
    }
  }

  if (!cfg) {
    return (
      <section className="wide">
        <h2>SharePoint</h2>
        {error ? <div className="banner">{error}</div> : <Skeleton style={{ height: 34 }} />}
      </section>
    );
  }
  const num = (k: keyof Sp) => (e: React.ChangeEvent<HTMLInputElement>) => setCfg({ ...cfg, [k]: Number(e.target.value) || 0 });

  return (
    <>
      <section className="wide">
        <h2>SharePoint (RAG com permissões)</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          Indexa document libraries via Microsoft Graph (app-only). Cada documento carrega a ACL do SharePoint e a
          busca só devolve o que a identidade do usuário (UPN + grupos Entra) pode ler. Sem ACL resolvida, ninguém vê.
          O usuário precisa ter entrado pelo login Microsoft para ter acesso.
        </p>
        {error && <div className="banner">{error}</div>}
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>Ligado</span>
            <input type="checkbox" checked={cfg.enabled} onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>Tenant</span>
            <input value={cfg.tenant} onChange={(e) => setCfg({ ...cfg, tenant: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>Client ID</span>
            <input value={cfg.client_id} onChange={(e) => setCfg({ ...cfg, client_id: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>Client secret {cfg.secret_configured && <em className="muted">(configurado)</em>}</span>
            <input
              type="password"
              autoComplete="new-password"
              value={secret}
              placeholder={cfg.secret_configured ? "•••••••• — digite para substituir" : "cole o segredo do app"}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
          <label className="settings-field">
            <span>Sites (um por linha: host:/sites/nome)</span>
            <textarea rows={3} value={sites} placeholder="empresa.sharepoint.com:/sites/rh" onChange={(e) => setSites(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>Bibliotecas (vazio = todas)</span>
            <input value={libs} placeholder="Documentos, Políticas" onChange={(e) => setLibs(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>Sincronizar a cada (min, 0 = manual)</span>
            <input type="number" min={0} value={cfg.sync_minutes} onChange={num("sync_minutes")} />
          </label>
          <label className="settings-field">
            <span>Reler ACLs a cada (min)</span>
            <input type="number" min={1} value={cfg.acl_refresh_minutes} onChange={num("acl_refresh_minutes")} />
          </label>
          <label className="settings-field">
            <span>ACL expira após (horas, 0 = nunca)</span>
            <input type="number" min={0} value={cfg.acl_max_age_hours} onChange={num("acl_max_age_hours")} />
          </label>
          <label className="settings-field">
            <span>Tamanho máx. por arquivo (MB)</span>
            <input type="number" min={1} value={cfg.max_file_mb} onChange={num("max_file_mb")} />
          </label>
        </div>
        <div className="admin-toolbar">
          <Button variant="primary" onClick={() => void save()}>Salvar</Button>
          <Button variant="secondary" disabled={!cfg.ready || !!status?.sync.running} onClick={() => void syncNow()}>
            {status?.sync.running ? "Sincronizando…" : "Sincronizar agora"}
          </Button>
        </div>
      </section>

      <section className="wide">
        <h2>Sincronização</h2>
        {status && (
          <>
            <p>
              Situação: <strong>{status.sync.running ? "em execução" : status.sync.status === "never" ? "nunca executada" : status.sync.status}</strong>
              {status.sync.finished_at && <span className="muted"> · fim {new Date(status.sync.finished_at).toLocaleString("pt-BR")}</span>}
              <span className="muted"> · {status.docs} documentos no índice</span>
            </p>
            {status.sync.error && <div className="banner">{status.sync.error}</div>}
            {Object.keys(status.sync.stats).length > 0 && (
              <p className="muted">
                {Object.entries(status.sync.stats).map(([k, v]) => `${STAT_LABELS[k] ?? k}: ${v}`).join(" · ")}
              </p>
            )}
            <table>
              <thead><tr><th>Site</th><th>Biblioteca</th><th>Documentos</th><th>Última sincronização</th></tr></thead>
              <tbody>
                {status.drives.length === 0 && <tr><td colSpan={4} className="muted">nenhuma biblioteca sincronizada ainda</td></tr>}
                {status.drives.map((d) => (
                  <tr key={d.drive_id}>
                    <td>{d.site}</td>
                    <td>{d.library}</td>
                    <td>{d.docs}</td>
                    <td className="muted">{d.last_sync_at ? new Date(d.last_sync_at).toLocaleString("pt-BR") : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>
    </>
  );
}
