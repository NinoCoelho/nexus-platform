import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type WorkerRow = { user_id: string; pid: number; alive: boolean; idle_secs: number };

/** Workers ativos por usuário (status do supervisor). */
export default function WorkersSection() {
  const [workers, setWorkers] = useState<WorkerRow[]>([]);

  const refresh = useMemo(() => async () => {
    setWorkers(await api<WorkerRow[]>("GET", "/admin/workers"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <section className="wide">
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
  );
}
