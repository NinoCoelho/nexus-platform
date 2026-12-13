import { useEffect, useMemo, useState } from "react";
import { api } from "../api";

type Invite = { token: string; email: string; link: string; expires_at: string; used_at: string | null };
type Plan = { id: string; name: string; quota_monthly_usd: number | null; gate_weekly_pct: number; resets_per_month: number };
type UserRow = { id: string; email: string; role: string; plan_id: string | null };
type SessionRow = { id: string; user_id: string; revoked_at: string | null };
type UsageRow = { user_id: string; calls: number; cost_usd: number };
type WorkerRow = { user_id: string; pid: number; alive: boolean; idle_secs: number };

export default function Admin() {
  const [invites, setInvites] = useState<Invite[]>([]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [usage, setUsage] = useState<UsageRow[]>([]);
  const [workers, setWorkers] = useState<WorkerRow[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [lastLink, setLastLink] = useState("");
  const [planName, setPlanName] = useState("");
  const [planQuota, setPlanQuota] = useState("10");

  const refresh = useMemo(() => async () => {
    setInvites(await api<Invite[]>("GET", "/admin/invites"));
    setPlans(await api<Plan[]>("GET", "/admin/plans"));
    setUsers(await api<UserRow[]>("GET", "/admin/users"));
    setSessions(await api<SessionRow[]>("GET", "/admin/sessions"));
    setUsage((await api<{ rows: UsageRow[] }>("GET", "/admin/usage")).rows);
    setWorkers(await api<WorkerRow[]>("GET", "/admin/workers"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <div className="admin">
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
            {users.map((u) => <tr key={u.id}><td>{u.email}</td><td>{u.role}</td></tr>)}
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
