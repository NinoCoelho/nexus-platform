// Credenciais de serviço da organização (write-only) — padrão do admin:
// toolbar com busca + "Nova credencial" (diálogo), linha clicável abre o
// diálogo de detalhe onde mora a ASSOCIAÇÃO (grants) — nunca edição inline.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, EmptyState, Skeleton, toast } from "../ui";
import { dateBr } from "./UsersSection";

type Grant = { subject_type: "user" | "plan" | "skill"; subject_id: string };
type OrgCred = {
  id: string;
  name: string;
  kind: string;
  created_at: string;
  updated_at: string;
  grants: Grant[];
};

const EMPTY_FORM = { name: "", value: "", kind: "api-key" };

export default function OrgCredentialsSection({ users }: { users: UserRow[] }) {
  const [creds, setCreds] = useState<OrgCred[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [detail, setDetail] = useState<OrgCred | null>(null);
  const [grantType, setGrantType] = useState<Grant["subject_type"]>("user");
  const [grantTarget, setGrantTarget] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<OrgCred | null>(null);

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setCreds(await api<OrgCred[]>("GET", "/admin/credentials/service"));
      } catch (e) {
        setError(String(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const emails = useMemo(() => new Map(users.map((u) => [u.id, u.email])), [users]);
  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () => creds.filter((c) => !term || c.name.toLowerCase().includes(term) || c.kind.toLowerCase().includes(term)),
    [creds, term],
  );

  /** Mantém o diálogo de detalhe em sync com o estado recarregado. */
  useEffect(() => {
    if (!detail) return;
    const fresh = creds.find((c) => c.id === detail.id);
    if (fresh && fresh !== detail) setDetail(fresh);
  }, [creds, detail]);

  function subjectLabel(g: Grant): string {
    if (g.subject_type === "user") return emails.get(g.subject_id) ?? g.subject_id;
    return g.subject_id;
  }

  async function createCredential() {
    setError("");
    try {
      await api("PUT", "/admin/credentials/service", form);
      setForm(EMPTY_FORM);
      setCreateOpen(false);
      toast("Credencial salva — o valor não é exibido novamente");
      void refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  async function setGrants(credId: string, grants: Grant[]) {
    setError("");
    try {
      const out = await api<{ grants: Grant[] }>(
        "PUT",
        `/admin/credentials/service/${credId}/grants`,
        { grants },
      );
      setCreds((prev) => prev.map((c) => (c.id === credId ? { ...c, grants: out.grants } : c)));
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <section className="wide">
      <h2>Credenciais da organização</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por nome ou tipo…"
          value={search}
          aria-label="Buscar credenciais"
          onChange={(e) => setSearch(e.target.value)}
        />
        <Button variant="primary" size="compact" onClick={() => setCreateOpen(true)}>
          Nova credencial
        </Button>
      </div>

      <p className="settings-help" style={{ marginTop: 0 }}>
        Chaves de serviço concedidas a usuários, grupos ou skills. Valores
        write-only — salvar substitui, nunca são exibidos de volta.
      </p>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          message={creds.length === 0 ? "nenhuma credencial org" : "nenhuma credencial para a busca"}
          action={creds.length === 0 ? { label: "Nova credencial", onClick: () => setCreateOpen(true) } : undefined}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Nome</th>
              <th>Tipo</th>
              <th>Grants</th>
              <th>Atualizada</th>
              <th aria-label="Ações" />
            </tr>
          </thead>
          <tbody>
            {filtered.map((cr) => (
              <tr
                key={cr.id}
                className="admin-row"
                tabIndex={0}
                aria-label={`Detalhes da credencial ${cr.name}`}
                onClick={() => setDetail(cr)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(cr)}
              >
                <td>
                  <strong>{cr.name}</strong>
                </td>
                <td className="muted">{cr.kind}</td>
                <td>
                  {cr.grants.length > 0 ? (
                    <span className="grant-chip" title={cr.grants.map(subjectLabel).join(", ")}>
                      {cr.grants.length} grant{cr.grants.length > 1 ? "s" : ""}
                    </span>
                  ) : (
                    <span className="muted">sem grant — ninguém resolve</span>
                  )}
                </td>
                <td className="muted">{dateBr(cr.updated_at)}</td>
                <td className="admin-actions-cell">
                  <button
                    className="icon-btn danger"
                    title="Excluir credencial"
                    aria-label={`Excluir credencial ${cr.name}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      setDeleteTarget(cr);
                    }}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {/* Criação em diálogo — nunca inline na toolbar. */}
      <Dialog
        open={createOpen}
        title="Nova credencial"
        onClose={() => setCreateOpen(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              Fechar
            </Button>
            <Button
              variant="primary"
              disabled={!form.name.trim() || !form.value}
              onClick={() => void createCredential()}
            >
              Salvar
            </Button>
          </>
        }
      >
        <p className="settings-help">
          Mesmo nome substitui o valor (write-only). O valor criptografado em
          repouso nunca volta para a UI.
        </p>
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>Nome</span>
            <input
              value={form.name}
              placeholder="ex.: jira-token"
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>Tipo</span>
            <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="api-key">api-key</option>
              <option value="token">token</option>
              <option value="secret">secret</option>
              <option value="login">login</option>
            </select>
          </label>
          <label className="settings-field">
            <span>Valor</span>
            <input
              type="password"
              value={form.value}
              placeholder="criptografado em repouso"
              onChange={(e) => setForm({ ...form, value: e.target.value })}
            />
          </label>
        </div>
      </Dialog>

      {/* Detalhe + grants (a associação mora AQUI, não na linha). */}
      <Dialog
        open={detail !== null}
        title={detail ? `Credencial — ${detail.name}` : "Credencial"}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <>
            <div className="admin-form-grid">
              <label className="settings-field">
                <span>Nome</span>
                <input readOnly value={detail.name} />
              </label>
              <label className="settings-field">
                <span>Tipo</span>
                <input readOnly value={detail.kind} />
              </label>
              <label className="settings-field">
                <span>Criada</span>
                <input readOnly value={dateBr(detail.created_at)} />
              </label>
            </div>

            <section className="settings-section admin-dsec" style={{ marginTop: "var(--space-4)" }}>
              <h3>Grants</h3>
              <p className="settings-help">
                Quem resolve esta credencial: usuários (id), grupos (id) ou
                skills (nome). Remover um grant reescreve a lista.
              </p>
              <div className="cred-list">
                {detail.grants.map((g, i) => (
                  <div key={`${g.subject_type}-${g.subject_id}-${i}`} className="cred-item">
                    <span className="cred-name">
                      {g.subject_type === "skill" ? "⚙" : g.subject_type === "plan" ? "◫" : "👤"}{" "}
                      {subjectLabel(g)}
                    </span>
                    <button
                      className="icon-btn danger"
                      title="Remover grant"
                      aria-label={`Remover grant ${subjectLabel(g)}`}
                      onClick={() =>
                        void setGrants(
                          detail.id,
                          detail.grants.filter((_, j) => j !== i),
                        )
                      }
                    >
                      ✕
                    </button>
                  </div>
                ))}
                {detail.grants.length === 0 && <p className="muted">sem grant — ninguém resolve</p>}
              </div>

              <div className="row" style={{ marginTop: "var(--space-3)" }}>
                <select
                  value={grantType}
                  aria-label="Tipo de grant"
                  onChange={(e) => {
                    setGrantType(e.target.value as Grant["subject_type"]);
                    setGrantTarget("");
                  }}
                >
                  <option value="user">usuário</option>
                  <option value="plan">grupo (id)</option>
                  <option value="skill">skill (nome)</option>
                </select>
                {grantType === "user" ? (
                  <select
                    value={grantTarget}
                    aria-label="Usuário do grant"
                    onChange={(e) => setGrantTarget(e.target.value)}
                  >
                    <option value="" disabled>
                      selecionar usuário…
                    </option>
                    {users.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.email}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    value={grantTarget}
                    placeholder={grantType === "skill" ? "nome da skill" : "id do grupo"}
                    onChange={(e) => setGrantTarget(e.target.value)}
                  />
                )}
                <Button
                  variant="primary"
                  disabled={!grantTarget.trim()}
                  onClick={() => {
                    if (!detail) return;
                    void setGrants(detail.id, [
                      ...detail.grants,
                      { subject_type: grantType, subject_id: grantTarget.trim() },
                    ]);
                    setGrantTarget("");
                  }}
                >
                  + grant
                </Button>
              </div>
            </section>
          </>
        )}
      </Dialog>

      <ConfirmDialog
        open={deleteTarget !== null}
        destructive
        title="Excluir credencial"
        message={
          deleteTarget
            ? `Excluir a credencial org “${deleteTarget.name}”? Quem dependia dela deixa de resolver.`
            : ""
        }
        confirmLabel="Excluir"
        onConfirm={() => {
          if (deleteTarget) void api("DELETE", `/admin/credentials/service/${deleteTarget.id}`).then(() => refresh());
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </section>
  );
}
