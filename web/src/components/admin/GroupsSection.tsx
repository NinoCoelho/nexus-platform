import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type Plan = { id: string; name: string; quota_monthly_usd: number | null; gate_weekly_pct: number; resets_per_month: number };

/** Ex-bloco "Planos" — comportamento idêntico; API continua /admin/plans. */
export default function GroupsSection() {
  const [plans, setPlans] = useState<Plan[]>([]);
  const [planName, setPlanName] = useState("");
  const [planQuota, setPlanQuota] = useState("10");

  const refresh = useMemo(() => async () => {
    setPlans(await api<Plan[]>("GET", "/admin/plans"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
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
  );
}
