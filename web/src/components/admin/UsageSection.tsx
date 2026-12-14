import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type UsageRow = { user_id: string; calls: number; cost_usd: number };

/** Uso por usuário (chamadas + custo). */
export default function UsageSection() {
  const [usage, setUsage] = useState<UsageRow[]>([]);

  const refresh = useMemo(() => async () => {
    setUsage((await api<{ rows: UsageRow[] }>("GET", "/admin/usage")).rows);
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <section className="wide">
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
  );
}
