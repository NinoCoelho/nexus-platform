// Identidade corporativa (Entra ID): login OIDC, mapa de grupos, sincronização
// de diretório e papéis. O segredo do app é WRITE-ONLY: salvar substitui, o
// valor nunca volta para a tela.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import type { UserRow } from "../../types";
import { Button } from "../Button";
import { Skeleton, toast } from "../ui";

type Oidc = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  client_secret_credential: string;
  secret_configured: boolean;
  redirect_uri: string;
  redirect_uri_effective: string;
  allowed_domains: string[];
  auto_provision: boolean;
  link_existing: boolean;
  link_master: boolean;
  label: string;
  sync_minutes: number;
};
type MapRow = { entra_group_id: string; label: string; plan_id: string | null; grant_role: string };
type SyncInfo = { status: string; running: boolean; finished_at: string | null; error: string; stats: Record<string, number> };
type Overview = { oidc: Oidc; group_map: MapRow[]; status: { directory: SyncInfo } };
type Group = { id: string; name: string };

export default function IdentitySection({ users, onRefreshUsers }: { users: UserRow[]; onRefreshUsers: () => void }) {
  const [data, setData] = useState<Overview | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [error, setError] = useState("");
  const [form, setForm] = useState<Oidc | null>(null);
  const [domains, setDomains] = useState("");
  const [secret, setSecret] = useState("");
  const [row, setRow] = useState<MapRow>({ entra_group_id: "", label: "", plan_id: null, grant_role: "" });
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [d, g] = await Promise.all([
        api<Overview>("GET", "/admin/identity"),
        api<Group[]>("GET", "/admin/groups"),
      ]);
      setData(d);
      setGroups(g);
      setForm(d.oidc);
      setDomains(d.oidc.allowed_domains.join(", "));
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function saveOidc() {
    if (!form) return;
    try {
      await api("PUT", "/admin/identity/oidc", {
        enabled: form.enabled,
        tenant: form.tenant,
        client_id: form.client_id,
        redirect_uri: form.redirect_uri,
        allowed_domains: domains.split(/[,;\s]+/).filter(Boolean),
        auto_provision: form.auto_provision,
        link_existing: form.link_existing,
        label: form.label,
        sync_minutes: form.sync_minutes,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast("Configuração do Entra ID salva");
      void refresh();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function addMapping() {
    try {
      await api("PUT", "/admin/identity/group-map", { ...row, plan_id: row.plan_id || null });
      setRow({ entra_group_id: "", label: "", plan_id: null, grant_role: "" });
      void refresh();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function removeMapping(id: string) {
    await api("DELETE", `/admin/identity/group-map/${encodeURIComponent(id)}`);
    void refresh();
  }

  async function syncDirectory() {
    setBusy(true);
    try {
      const r = await api<Record<string, number>>("POST", "/admin/identity/directory-sync");
      toast(`Diretório sincronizado — ${r.disabled ?? 0} desativada(s), ${r.updated ?? 0} atualizada(s)`);
      void refresh();
      onRefreshUsers();
    } catch (e) {
      toast(String(e), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setRole(u: UserRow, role: string) {
    try {
      await api("PUT", `/admin/users/${u.id}/role`, { role });
      onRefreshUsers();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function setStatus(u: UserRow, status: "active" | "disabled") {
    try {
      await api("POST", `/admin/users/${u.id}/status`, { status });
      onRefreshUsers();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  if (!data || !form) {
    return (
      <section className="wide">
        <h2>Identidade (Entra ID)</h2>
        {error ? <div className="banner">{error}</div> : <Skeleton style={{ height: 34 }} />}
      </section>
    );
  }
  const dir = data.status.directory;

  return (
    <>
      <section className="wide">
        <h2>Login com Microsoft (Entra ID)</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          Complementa a senha — não a substitui. Registre o app no Entra com o redirect abaixo (guia em
          docs/enterprise-identity-kb.md). O segredo do app é write-only.
        </p>
        {error && <div className="banner">{error}</div>}
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>Ligado</span>
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>Tenant (GUID ou domínio)</span>
            <input value={form.tenant} onChange={(e) => setForm({ ...form, tenant: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>Client ID</span>
            <input value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>Client secret {form.secret_configured && <em className="muted">(configurado)</em>}</span>
            <input
              type="password"
              autoComplete="new-password"
              value={secret}
              placeholder={form.secret_configured ? "•••••••• — digite para substituir" : "cole o segredo do app"}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
          <label className="settings-field">
            <span>Redirect URI</span>
            <input
              value={form.redirect_uri}
              placeholder={form.redirect_uri_effective}
              onChange={(e) => setForm({ ...form, redirect_uri: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>Domínios permitidos (vazio = ninguém)</span>
            <input value={domains} placeholder="empresa.com, filial.com" onChange={(e) => setDomains(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>Provisionar contas no 1º login</span>
            <input type="checkbox" checked={form.auto_provision} onChange={(e) => setForm({ ...form, auto_provision: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>Ligar conta existente pelo e-mail</span>
            <input type="checkbox" checked={form.link_existing} onChange={(e) => setForm({ ...form, link_existing: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>Texto do botão</span>
            <input value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>Sincronizar diretório a cada (min, 0 = manual)</span>
            <input
              type="number"
              min={0}
              value={form.sync_minutes}
              onChange={(e) => setForm({ ...form, sync_minutes: Number(e.target.value) || 0 })}
            />
          </label>
        </div>
        <div className="admin-toolbar">
          <Button variant="primary" onClick={() => void saveOidc()}>Salvar</Button>
          <span className="muted">
            {form.ready ? "Pronto: o botão aparece na tela de login." : "Incompleto: preencha tenant e client ID e ligue."}
          </span>
        </div>
      </section>

      <section className="wide">
        <h2>Grupos do Entra → grupos do platform</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          Aplicado a cada login e na sincronização. Informe o Object ID do grupo no Entra. “Editor da KB” só é
          concedido (e retirado) quando veio daqui — nunca mexe em administradores.
        </p>
        <table>
          <thead>
            <tr><th>Grupo Entra (Object ID)</th><th>Rótulo</th><th>Grupo do platform</th><th>Papel</th><th aria-label="Ações" /></tr>
          </thead>
          <tbody>
            {data.group_map.map((m) => (
              <tr key={m.entra_group_id}>
                <td><code>{m.entra_group_id}</code></td>
                <td>{m.label}</td>
                <td>{groups.find((g) => g.id === m.plan_id)?.name ?? <span className="muted">—</span>}</td>
                <td>{m.grant_role === "kb-editor" ? "Editor da KB" : <span className="muted">—</span>}</td>
                <td className="admin-actions-cell">
                  <button className="icon-btn danger" aria-label={`Remover mapeamento ${m.label || m.entra_group_id}`} onClick={() => void removeMapping(m.entra_group_id)}>✕</button>
                </td>
              </tr>
            ))}
            <tr>
              <td><input aria-label="Object ID do grupo" value={row.entra_group_id} onChange={(e) => setRow({ ...row, entra_group_id: e.target.value })} /></td>
              <td><input aria-label="Rótulo" value={row.label} onChange={(e) => setRow({ ...row, label: e.target.value })} /></td>
              <td>
                <select aria-label="Grupo do platform" value={row.plan_id ?? ""} onChange={(e) => setRow({ ...row, plan_id: e.target.value || null })}>
                  <option value="">— nenhum —</option>
                  {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                </select>
              </td>
              <td>
                <select aria-label="Papel" value={row.grant_role} onChange={(e) => setRow({ ...row, grant_role: e.target.value })}>
                  <option value="">usuário</option>
                  <option value="kb-editor">Editor da KB</option>
                </select>
              </td>
              <td><Button size="compact" variant="primary" disabled={!row.entra_group_id.trim()} onClick={() => void addMapping()}>Adicionar</Button></td>
            </tr>
          </tbody>
        </table>
      </section>

      <section className="wide">
        <h2>Diretório</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          Contas removidas ou desativadas no Entra são desligadas aqui e têm todas as sessões revogadas. Erros
          transitórios do Graph nunca desativam ninguém. Administradores não são desativados por este job.
        </p>
        <div className="admin-toolbar">
          <Button variant="secondary" loading={busy} disabled={!form.ready} onClick={() => void syncDirectory()}>
            Sincronizar agora
          </Button>
          <span className="muted">
            {dir.status === "never" ? "nunca executada" : `última: ${dir.status}${dir.error ? ` — ${dir.error}` : ""}`}
            {dir.stats && dir.stats.checked !== undefined ? ` · ${dir.stats.checked} verificadas` : ""}
          </span>
        </div>
      </section>

      <section className="wide">
        <h2>Papéis e acesso</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          Editores da KB escrevem na Base de Conhecimento. Desativar revoga as sessões na hora.
        </p>
        <table>
          <thead>
            <tr><th>Usuário</th><th>Papel</th><th>Situação</th><th aria-label="Ações" /></tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.email}</td>
                <td>
                  {u.role === "master" ? (
                    <span className="muted">administrador</span>
                  ) : (
                    <select aria-label={`Papel de ${u.email}`} value={u.role} onChange={(e) => void setRole(u, e.target.value)}>
                      <option value="user">usuário</option>
                      <option value="kb-editor">editor da KB</option>
                    </select>
                  )}
                </td>
                <td>{u.status === "active" ? "ativo" : <strong>{u.status}</strong>}</td>
                <td>
                  {u.role !== "master" && (
                    <Button size="compact" variant="ghost" onClick={() => void setStatus(u, u.status === "active" ? "disabled" : "active")}>
                      {u.status === "active" ? "Desativar" : "Reativar"}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
