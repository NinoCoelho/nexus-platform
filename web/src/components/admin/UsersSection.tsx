import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { Dialog } from "../ui";

export type UserRow = {
  id: string;
  email: string;
  role: string;
  plan_id: string | null;
  quota_limit?: number | null; // ausente/None = segue o teto do grupo
};
type Invite = { token: string; email: string; link: string; expires_at: string; used_at: string | null };
type LimitTarget = { id: string; email: string };

/** Usuários + Convites: listagem, skills por usuário, limite mensal
 * individual e criação de convites. */
export default function UsersSection({ users }: { users: UserRow[] }) {
  const [invites, setInvites] = useState<Invite[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [lastLink, setLastLink] = useState("");
  const [skillsUser, setSkillsUser] = useState<{ id: string; email: string } | null>(null);
  const [userSkills, setUserSkills] = useState<{ name: string; enabled: boolean }[]>([]);
  const [limitUser, setLimitUser] = useState<LimitTarget | null>(null);
  const [followGroup, setFollowGroup] = useState(true);
  const [limitValue, setLimitValue] = useState("");
  const [limitOverrides, setLimitOverrides] = useState<Record<string, number | null>>({});
  const [error, setError] = useState("");

  const refresh = useMemo(() => async () => {
    setInvites(await api<Invite[]>("GET", "/admin/invites"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  /** Limite exibido = override local (pós-salvar) senão o valor do payload. */
  function limitOf(u: UserRow): number | null {
    return u.id in limitOverrides ? limitOverrides[u.id] : (u.quota_limit ?? null);
  }

  function openLimit(u: UserRow) {
    const lim = limitOf(u);
    setLimitUser({ id: u.id, email: u.email });
    setFollowGroup(lim == null);
    setLimitValue(lim == null ? "" : String(lim));
  }

  const limitNum = parseFloat(limitValue);
  const limitValid = followGroup || (Number.isFinite(limitNum) && limitNum >= 0);

  async function saveLimit() {
    if (!limitUser || !limitValid) return;
    try {
      const quota = followGroup || !Number.isFinite(limitNum) ? null : limitNum;
      await api("PUT", `/admin/users/${limitUser.id}/limits`, { quota_monthly_usd: quota });
      setLimitOverrides((prev) => ({ ...prev, [limitUser.id]: quota }));
      setLimitUser(null);
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <section className="wide">
      <h2>Usuários</h2>
      {error && <div className="banner">{error}</div>}
      <table>
        <tbody>
          {users.map((u) => {
            const lim = limitOf(u);
            return (
              <tr key={u.id}>
                <td>{u.email}</td>
                <td>{u.role}</td>
                <td>
                  {lim == null
                    ? <span className="muted">segue o grupo</span>
                    : `$${lim}/mês`}
                </td>
                <td>
                  <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                    <button onClick={() => openLimit(u)}>limite</button>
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
                  </div>
                </td>
              </tr>
            );
          })}
          {users.length === 0 && <tr><td className="muted">nenhum usuário</td><td /><td /><td /></tr>}
        </tbody>
      </table>

      <h2 style={{ marginTop: "var(--space-4)" }}>Convites</h2>
      <div className="row">
        <input placeholder="email do convidado" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} />
        <button onClick={async () => {
          try {
            const inv = await api<Invite>("POST", "/admin/invites", { email: inviteEmail });
            setLastLink(inv.link);
            void refresh();
          } catch (e) {
            setError(String(e));
          }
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

      <Dialog
        open={limitUser !== null}
        title={`Limite mensal — ${limitUser?.email ?? ""}`}
        onClose={() => setLimitUser(null)}
        actions={
          <>
            <button onClick={() => setLimitUser(null)}>Cancelar</button>
            <button onClick={() => void saveLimit()} disabled={!limitValid}>Salvar</button>
          </>
        }
      >
        <p className="muted" style={{ marginTop: 0, fontSize: 12.5 }}>
          O teto MAIS restritivo vence: min(limite individual, quota do grupo).
          “Segue o grupo” remove o teto individual (voltar a valer vale a partir
          do próximo período mensal).
        </p>
        <label style={{ display: "flex", gap: 6, alignItems: "center", fontSize: 12.5, cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={followGroup}
            onChange={(e) => setFollowGroup(e.target.checked)}
          />
          segue o grupo
        </label>
        {!followGroup && (
          <input
            placeholder="quota mensal US$"
            value={limitValue}
            onChange={(e) => setLimitValue(e.target.value)}
            style={{ marginTop: 8, width: 200 }}
            inputMode="decimal"
          />
        )}
      </Dialog>
    </section>
  );
}
