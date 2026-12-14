import { Fragment, useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type Group = {
  id: string;
  name: string;
  quota_monthly_usd: number | null;
  gate_weekly_pct: number;
  resets_per_month: number;
};
type UserLite = { id: string; plan_id: string | null };
type GroupSkillMap = Record<string, boolean>; // ausente = segue o seed/grants

/** Grupos (ex-"Planos"): quota mensal, gate semanal, nº de usuários e
 * toggles allow/deny de skills por grupo. Expansão por linha traz edição
 * (PATCH) + skills. */
export default function GroupsSection() {
  const [groups, setGroups] = useState<Group[]>([]);
  const [usersByPlan, setUsersByPlan] = useState<Record<string, number>>({});
  const [skillNames, setSkillNames] = useState<string[]>([]);
  const [groupSkills, setGroupSkills] = useState<Record<string, GroupSkillMap>>({});
  const [expanded, setExpanded] = useState<string | null>(null);
  const [editForm, setEditForm] = useState({ name: "", quota: "", gate: "" });
  const [createForm, setCreateForm] = useState({ name: "", quota: "", gate: "25" });
  const [error, setError] = useState("");

  const refresh = useMemo(() => async () => {
    try {
      const [gs, us, sk] = await Promise.all([
        api<Group[]>("GET", "/admin/groups"),
        api<UserLite[]>("GET", "/admin/users"),
        api<{ skills: { name: string }[] }>("GET", "/api/skills"),
      ]);
      setGroups(gs);
      const counts: Record<string, number> = {};
      for (const u of us) if (u.plan_id) counts[u.plan_id] = (counts[u.plan_id] ?? 0) + 1;
      setUsersByPlan(counts);
      setSkillNames(sk.skills.map((s) => s.name));
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  function toggleRow(id: string) {
    if (expanded === id) { setExpanded(null); return; }
    const g = groups.find((x) => x.id === id);
    if (g) {
      setEditForm({
        name: g.name,
        quota: g.quota_monthly_usd == null ? "" : String(g.quota_monthly_usd),
        gate: String(g.gate_weekly_pct),
      });
    }
    setExpanded(id);
    if (!groupSkills[id]) {
      api<GroupSkillMap>("GET", `/admin/groups/${id}/skills`).then(
        (skills) => setGroupSkills((prev) => ({ ...prev, [id]: skills })),
        (e) => setError(String(e)),
      );
    }
  }

  async function toggleSkill(groupId: string, name: string, enabled: boolean) {
    try {
      await api("PUT", `/admin/groups/${groupId}/skills/${encodeURIComponent(name)}`, { enabled });
      setGroupSkills((prev) => ({ ...prev, [groupId]: { ...prev[groupId], [name]: enabled } }));
    } catch (e) {
      setError(String(e));
    }
  }

  async function saveGroup(id: string) {
    const quota = parseFloat(editForm.quota);
    const gate = parseFloat(editForm.gate);
    try {
      await api("PATCH", `/admin/groups/${id}`, {
        name: editForm.name.trim() || undefined,
        quota_monthly_usd: Number.isFinite(quota) ? quota : null, // PATCH parcial: null = manter
        ...(Number.isFinite(gate) ? { gate_weekly_pct: gate } : {}),
      });
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  async function createGroup() {
    const quota = parseFloat(createForm.quota);
    const gate = parseFloat(createForm.gate);
    try {
      await api("POST", "/admin/groups", {
        name: createForm.name.trim(),
        quota_monthly_usd: Number.isFinite(quota) ? quota : null,
        gate_weekly_pct: Number.isFinite(gate) ? gate : 25,
      });
      setCreateForm({ name: "", quota: "", gate: "25" });
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <section className="wide">
      <h2>Grupos</h2>
      {error && <div className="banner">{error}</div>}
      <p className="muted" style={{ marginTop: 0, fontSize: 12.5 }}>
        Quota mensal em US$ (vazio = ilimitado). Gate semanal = % do teto
        liberado por semana. Expanda um grupo para editar e ligar/desligar
        skills — negada, a skill sai do catálogo dos usuários do grupo.
      </p>
      <div className="row">
        <input placeholder="nome do grupo" value={createForm.name} onChange={(e) => setCreateForm({ ...createForm, name: e.target.value })} style={{ width: 160 }} />
        <input placeholder="quota mensal US$ (vazio = ilimitado)" value={createForm.quota} onChange={(e) => setCreateForm({ ...createForm, quota: e.target.value })} style={{ width: 210 }} />
        <input placeholder="gate semanal %" value={createForm.gate} onChange={(e) => setCreateForm({ ...createForm, gate: e.target.value })} style={{ width: 110 }} />
        <button onClick={() => void createGroup()} disabled={!createForm.name.trim()}>Criar grupo</button>
      </div>
      <table>
        <tbody>
          {groups.map((g) => (
            <Fragment key={g.id}>
              <tr>
                <td><strong>{g.name}</strong></td>
                <td>{g.quota_monthly_usd == null ? "ilimitado" : `$${g.quota_monthly_usd}/mês`}</td>
                <td>gate {g.gate_weekly_pct}%</td>
                <td className="muted">{usersByPlan[g.id] ?? 0} usuários</td>
                <td>
                  <button className="icon-btn" title="detalhes" onClick={() => toggleRow(g.id)}>
                    {expanded === g.id ? "▾" : "▸"}
                  </button>
                </td>
              </tr>
              {expanded === g.id && (
                <tr className="group-detail">
                  <td colSpan={5}>
                    <div className="group-edit-row">
                      <input placeholder="nome" value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} style={{ width: 160 }} />
                      <input placeholder="quota mensal US$ (vazio = manter)" value={editForm.quota} onChange={(e) => setEditForm({ ...editForm, quota: e.target.value })} style={{ width: 200 }} />
                      <input placeholder="gate semanal %" value={editForm.gate} onChange={(e) => setEditForm({ ...editForm, gate: e.target.value })} style={{ width: 110 }} />
                      <button onClick={() => void saveGroup(g.id)}>Salvar</button>
                    </div>
                    <div className="group-skills">
                      {skillNames.map((name) => {
                        const enabled = groupSkills[g.id]?.[name] !== false;
                        return (
                          <label key={name} className="group-skill-item">
                            <input
                              type="checkbox"
                              checked={enabled}
                              onChange={(e) => void toggleSkill(g.id, name, e.target.checked)}
                            />
                            {name}
                            <span className="muted">{enabled ? "permitida" : "negada"}</span>
                          </label>
                        );
                      })}
                      {skillNames.length === 0 && <span className="muted">nenhuma skill no deployment</span>}
                    </div>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
          {groups.length === 0 && <tr><td className="muted">nenhum grupo</td><td /><td /><td /><td /></tr>}
        </tbody>
      </table>
    </section>
  );
}
