import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { Dialog } from "../ui";

export type UserRow = { id: string; email: string; role: string; plan_id: string | null };
type Invite = { token: string; email: string; link: string; expires_at: string; used_at: string | null };

/** Usuários + Convites: listagem, skills por usuário e criação de convites. */
export default function UsersSection({ users }: { users: UserRow[] }) {
  const [invites, setInvites] = useState<Invite[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [lastLink, setLastLink] = useState("");
  const [skillsUser, setSkillsUser] = useState<{ id: string; email: string } | null>(null);
  const [userSkills, setUserSkills] = useState<{ name: string; enabled: boolean }[]>([]);

  const refresh = useMemo(() => async () => {
    setInvites(await api<Invite[]>("GET", "/admin/invites"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <section className="wide">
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

      <h2 style={{ marginTop: "var(--space-4)" }}>Convites</h2>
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
    </section>
  );
}
