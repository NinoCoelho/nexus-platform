import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { Dialog } from "../components/ui";

type Invite = { token: string; email: string; link: string; expires_at: string; used_at: string | null };
type Plan = { id: string; name: string; quota_monthly_usd: number | null; gate_weekly_pct: number; resets_per_month: number };
type UserRow = { id: string; email: string; role: string; plan_id: string | null };
type SessionRow = { id: string; user_id: string; revoked_at: string | null };
type UsageRow = { user_id: string; calls: number; cost_usd: number };
type WorkerRow = { user_id: string; pid: number; alive: boolean; idle_secs: number };
type Grant = { subject_type: "user" | "plan" | "skill"; subject_id: string };
type OrgCred = { id: string; name: string; kind: string; grants: Grant[] };

export default function Admin() {
  const [invites, setInvites] = useState<Invite[]>([]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [skillsUser, setSkillsUser] = useState<{ id: string; email: string } | null>(null);
  const [userSkills, setUserSkills] = useState<{ name: string; enabled: boolean }[]>([]);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [usage, setUsage] = useState<UsageRow[]>([]);
  const [workers, setWorkers] = useState<WorkerRow[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [lastLink, setLastLink] = useState("");
  const [planName, setPlanName] = useState("");
  const [planQuota, setPlanQuota] = useState("10");
  const [orgCreds, setOrgCreds] = useState<OrgCred[]>([]);
  const [credForm, setCredForm] = useState({ name: "", value: "", kind: "api-key" });
  const [grantForm, setGrantForm] = useState<{ credId: string; type: Grant["subject_type"]; id: string }>({ credId: "", type: "skill", id: "" });

  const refresh = useMemo(() => async () => {
    setInvites(await api<Invite[]>("GET", "/admin/invites"));
    setPlans(await api<Plan[]>("GET", "/admin/plans"));
    setUsers(await api<UserRow[]>("GET", "/admin/users"));
    setSessions(await api<SessionRow[]>("GET", "/admin/sessions"));
    setUsage((await api<{ rows: UsageRow[] }>("GET", "/admin/usage")).rows);
    setWorkers(await api<WorkerRow[]>("GET", "/admin/workers"));
    setOrgCreds(await api<OrgCred[]>("GET", "/admin/credentials/service"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <div className="admin">
      <section className="wide">
        <h2>Credenciais da organização</h2>
        <p className="muted" style={{ marginTop: 0, fontSize: 12.5 }}>
          Chaves de serviço (API keys, tokens) que o admin cria e concede a
          usuários, planos ou skills. Valores write-only — salvar substitui,
          nunca são exibidos de volta.
        </p>
        <div className="row">
          <input placeholder="nome (ex.: jira-token)" value={credForm.name} onChange={(e) => setCredForm({ ...credForm, name: e.target.value })} style={{ width: 170 }} />
          <select value={credForm.kind} onChange={(e) => setCredForm({ ...credForm, kind: e.target.value })}>
            <option value="api-key">api-key</option>
            <option value="token">token</option>
            <option value="secret">secret</option>
            <option value="login">login</option>
          </select>
          <input type="password" placeholder="valor (criptografado)" value={credForm.value} onChange={(e) => setCredForm({ ...credForm, value: e.target.value })} style={{ flex: 1 }} />
          <button onClick={async () => {
            await api("PUT", "/admin/credentials/service", credForm);
            setCredForm({ name: "", value: "", kind: "api-key" });
            void refresh();
          }} disabled={!credForm.name.trim() || !credForm.value}>Criar/atualizar</button>
        </div>
        <table>
          <tbody>
            {orgCreds.map((cr) => (
              <tr key={cr.id}>
                <td><strong>{cr.name}</strong> <span className="muted">({cr.kind})</span></td>
                <td>
                  {cr.grants.map((g, i) => (
                    <span key={i} className="grant-chip" title={`${g.subject_type}: ${g.subject_id}`}>
                      {g.subject_type === "skill" ? "⚙" : g.subject_type === "plan" ? "◫" : "👤"} {g.subject_id.slice(0, 12)}
                    </span>
                  ))}
                  {cr.grants.length === 0 && <span className="muted">sem grant — ninguém resolve</span>}
                </td>
                <td>
                  <div className="row" style={{ gap: 6, flexWrap: "wrap", justifyContent: "flex-end" }}>
                    <select value={grantForm.credId === cr.id ? grantForm.type : ""} onChange={(e) => setGrantForm({ credId: cr.id, type: e.target.value as Grant["subject_type"], id: grantForm.id })}>
                      <option value="" disabled>conceder…</option>
                      <option value="skill">skill</option>
                      <option value="user">usuário (id)</option>
                      <option value="plan">plano (id)</option>
                    </select>
                    {grantForm.credId === cr.id && (
                      <input placeholder={grantForm.type === "skill" ? "nome da skill" : "id"} value={grantForm.id} onChange={(e) => setGrantForm({ ...grantForm, id: e.target.value })} style={{ width: 150 }} />
                    )}
                    {grantForm.credId === cr.id && (
                      <button onClick={async () => {
                        await api("PUT", `/admin/credentials/service/${cr.id}/grants`, { grants: [...cr.grants, { subject_type: grantForm.type, subject_id: grantForm.id }] });
                        setGrantForm({ credId: "", type: "skill", id: "" });
                        void refresh();
                      }} disabled={!grantForm.id.trim()}>+ grant</button>
                    )}
                    <button className="danger" onClick={async () => {
                      await api("DELETE", `/admin/credentials/service/${cr.id}`);
                      void refresh();
                    }}>✕</button>
                  </div>
                </td>
              </tr>
            ))}
            {orgCreds.length === 0 && <tr><td className="muted">nenhuma credencial org</td><td /><td /></tr>}
          </tbody>
        </table>
      </section>

      <section className="wide">
        <h2>Convites</h2>
        <div className="row">
          <input placeholder="email do convidado" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} />
          <button onClick={async () => {
            const inv = await api<Invite>("POST", "/admin/invites", { email: inviteEmail });
            setLastLink(inv.link);
            void refresh();
          }}>Criar convite</button>
        </div>
        {lastLink && <p>Link: <code>{lastLink}</code></p>}
        <table>
          <tbody>
            {invites.map((inv) => (
              <tr key={inv.token}>
                <td>{inv.email}</td>
                <td>{inv.used_at ? "usado" : "pendente"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="wide">
        <h2>Planos</h2>
        <div className="row">
          <input placeholder="nome" value={planName} onChange={(e) => setPlanName(e.target.value)} />
          <input placeholder="quota mensal US$ (vazio = ilimitado)" value={planQuota} onChange={(e) => setPlanQuota(e.target.value)} />
          <button onClick={async () => {
            const quota = parseFloat(planQuota);
            await api("POST", "/admin/plans", {
              name: planName,
              quota_monthly_usd: Number.isFinite(quota) ? quota : null,
            });
            void refresh();
          }}>Criar plano</button>
        </div>
        <table>
          <tbody>
            {plans.map((p) => (
              <tr key={p.id}>
                <td>{p.name}</td>
                <td>{p.quota_monthly_usd == null ? "ilimitado" : `$${p.quota_monthly_usd}/mês`}</td>
                <td>gate {p.gate_weekly_pct}%</td>
                <td>{p.resets_per_month} resets</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Usuários</h2>
        <table>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.email}</td>
                <td>{u.role}</td>
                <td>
                  <button
                    onClick={async () => {
                      const data = await api<{ skills: { name: string; enabled: boolean }[] }>(
                        "GET",
                        `/admin/users/${u.id}/skills`,
                      );
                      setUserSkills(data.skills ?? []);
                      setSkillsUser({ id: u.id, email: u.email });
                    }}
                  >
                    skills
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Sessões (revogar em 1 clique)</h2>
        <table>
          <tbody>
            {sessions.map((s) => (
              <tr key={s.id}>
                <td>{s.user_id.slice(0, 8)}…</td>
                <td>{s.revoked_at ? "revogada" : "ativa"}</td>
                <td>
                  {!s.revoked_at && (
                    <button onClick={async () => {
                      await api("DELETE", `/admin/sessions/${s.id}`);
                      void refresh();
                    }}>Revogar</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Uso</h2>
        <table>
          <tbody>
            {usage.map((row) => (
              <tr key={row.user_id}>
                <td>{row.user_id.slice(0, 8)}…</td>
                <td>{row.calls} chamadas</td>
                <td>${Number(row.cost_usd).toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <Dialog
        open={skillsUser !== null}
        title={`Skills — ${skillsUser?.email ?? ""}`}
        onClose={() => setSkillsUser(null)}
      >
        <p className="muted" style={{ marginTop: 0, fontSize: 12.5 }}>
          Toggles por usuário (§14.1): desligada, a skill some do catálogo do
          worker do usuário na próxima mensagem. Vale ao vivo.
        </p>
        <div className="cred-list">
          {userSkills.map((sk) => (
            <div key={sk.name} className="cred-item">
              <span className="cred-name">{sk.name}</span>
              <label style={{ display: "flex", gap: 6, alignItems: "center", fontSize: 12, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={sk.enabled}
                  onChange={async (e) => {
                    const enabled = e.target.checked;
                    await api("PUT", `/admin/users/${skillsUser?.id}/skills/${encodeURIComponent(sk.name)}`, { enabled });
                    setUserSkills((prev) => prev.map((x) => (x.name === sk.name ? { ...x, enabled } : x)));
                  }}
                />
                {sk.enabled ? "ligada" : "desligada"}
              </label>
            </div>
          ))}
          {userSkills.length === 0 && <p className="muted">nenhuma skill no deployment</p>}
        </div>
      </Dialog>

      <section>
        <h2>Workers</h2>
        <table>
          <tbody>
            {workers.map((w) => (
              <tr key={w.user_id}>
                <td>{w.user_id.slice(0, 8)}…</td>
                <td>{w.alive ? `vivo (idle ${w.idle_secs}s)` : "morto"}</td>
              </tr>
            ))}
            {workers.length === 0 && <tr><td className="muted">nenhum worker ativo</td></tr>}
          </tbody>
        </table>
      </section>
    </div>
  );
}
