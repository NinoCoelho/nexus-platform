import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type SessionRow = { id: string; user_id: string; revoked_at: string | null };

/** Sessões de autenticação — revogação em 1 clique. */
export default function SessionsSection() {
  const [sessions, setSessions] = useState<SessionRow[]>([]);

  const refresh = useMemo(() => async () => {
    setSessions(await api<SessionRow[]>("GET", "/admin/sessions"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <section className="wide">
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
  );
}
