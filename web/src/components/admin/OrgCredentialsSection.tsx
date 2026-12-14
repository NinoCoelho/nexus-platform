import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";

type Grant = { subject_type: "user" | "plan" | "skill"; subject_id: string };
type OrgCred = { id: string; name: string; kind: string; grants: Grant[] };

/** Credenciais de serviço da organização (write-only) + grants. */
export default function OrgCredentialsSection() {
  const [orgCreds, setOrgCreds] = useState<OrgCred[]>([]);
  const [credForm, setCredForm] = useState({ name: "", value: "", kind: "api-key" });
  const [grantForm, setGrantForm] = useState<{ credId: string; type: Grant["subject_type"]; id: string }>({ credId: "", type: "skill", id: "" });

  const refresh = useMemo(() => async () => {
    setOrgCreds(await api<OrgCred[]>("GET", "/admin/credentials/service"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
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
  );
}
