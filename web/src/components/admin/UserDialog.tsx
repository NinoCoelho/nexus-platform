// Diálogo do usuário (wide) — Conta · Skills visíveis · Uso · Ações.
//
// A associação usuário→grupo mora AQUI (contrato de UX: associação mora no
// diálogo da entidade); skills e quota são SEMPRE do grupo — o admin não
// configura nenhum knob individual, só enxerga. Salvar grupo = PUT
// /admin/users/{id} direto no select.

import { useEffect, useMemo, useState } from "react";
import { adminUserQuota, api, putUserGroup, revokeUserSessions } from "../../api";
import type { GroupRow, QuotaSnapshot, UsageRow, UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, toast } from "../ui";

type SkillView = { name: string; enabled: boolean };

/** Janela do mês corrente (ISO) — recorte do /admin/usage no diálogo. */
function monthWindow(): { start: string; end: string } {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), 1);
  const end = new Date(now.getFullYear(), now.getMonth() + 1, 0, 23, 59, 59);
  return { start: start.toISOString(), end: end.toISOString() };
}

export default function UserDialog({
  user,
  groups,
  onClose,
  onChanged,
}: {
  user: UserRow;
  groups: GroupRow[];
  onClose: () => void;
  /** Usuário mudou (grupo/sessões) — o pai revalida as listas. */
  onChanged: () => void;
}) {
  const [groupId, setGroupId] = useState(user.group_id ?? "");
  const [savingGroup, setSavingGroup] = useState(false);
  const [skills, setSkills] = useState<SkillView[]>([]);
  const [usage, setUsage] = useState<UsageRow | null>(null);
  const [quota, setQuota] = useState<QuotaSnapshot | null>(null);
  const [confirm, setConfirm] = useState<null | "revoke" | "quota">(null);
  const [error, setError] = useState("");

  // Dados do diálogo (skills visíveis, uso do mês, quota restante).
  useEffect(() => {
    let cancelled = false;
    const { start, end } = monthWindow();
    const qs = `user_id=${encodeURIComponent(user.id)}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
    Promise.allSettled([
      api<{ skills: SkillView[] }>("GET", `/admin/users/${user.id}/skills`),
      api<{ rows: UsageRow[] }>("GET", `/admin/usage?${qs}`),
      adminUserQuota(user.id),
    ]).then(([sk, us, q]) => {
      if (cancelled) return;
      if (sk.status === "fulfilled") setSkills(sk.value.skills ?? []);
      if (us.status === "fulfilled") setUsage(us.value.rows[0] ?? null);
      if (q.status === "fulfilled") setQuota(q.value);
      if (sk.status === "rejected" && us.status === "rejected" && q.status === "rejected") {
        setError(String(sk.reason));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [user.id]);

  const remaining = useMemo(() => {
    if (!quota || quota.unlimited) return null;
    const used = (quota.consumed_usd ?? 0) + (quota.reserved_usd ?? 0);
    return Math.max(0, (quota.allowance_usd ?? 0) - used);
  }, [quota]);

  async function changeGroup(next: string) {
    if (!next || next === groupId) return;
    setSavingGroup(true);
    setError("");
    try {
      await putUserGroup(user.id, next);
      setGroupId(next);
      onChanged();
      toast("Usuário movido de grupo — o teto novo já vale (para baixo).");
    } catch (e) {
      setError(String(e));
    } finally {
      setSavingGroup(false);
    }
  }

  async function runConfirm() {
    if (!confirm) return;
    setError("");
    try {
      if (confirm === "revoke") {
        const out = await revokeUserSessions(user.id);
        toast(`${out.revoked} sessão(ões) revogada(s)`);
      } else {
        await api("POST", `/admin/users/${user.id}/quota-reset`);
        const { start, end } = monthWindow();
        const qs = `user_id=${encodeURIComponent(user.id)}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
        const [q, us] = await Promise.all([
          adminUserQuota(user.id),
          api<{ rows: UsageRow[] }>("GET", `/admin/usage?${qs}`),
        ]);
        setQuota(q);
        setUsage(us.rows[0] ?? null);
        toast("Quota do mês resetada");
      }
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <Dialog open title={`Usuário — ${user.email}`} onClose={onClose} wide>
      {error && <div className="banner" style={{ marginBottom: "var(--space-3)" }}>{error}</div>}

      {/* ── Conta ────────────────────────────────────────────────────── */}
      <section className="settings-section admin-dsec">
        <h3>Conta</h3>
        <p className="settings-help">
          Email e papel vêm do convite/autenticação. O grupo define o teto
          mensal e as skills visíveis — mover já vale na hora.
        </p>
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>Email</span>
            <input value={user.email} readOnly aria-label="Email do usuário" />
          </label>
          <label className="settings-field">
            <span>Papel</span>
            <input value={user.role} readOnly aria-label="Papel do usuário" />
          </label>
          <label className="settings-field">
            <span>Grupo</span>
            <select
              value={groupId}
              disabled={savingGroup}
              aria-label="Grupo do usuário"
              onChange={(e) => void changeGroup(e.target.value)}
            >
              {groupId === "" && <option value="">sem grupo</option>}
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {/* ── Skills visíveis (herdadas do grupo; read-only) ───────────── */}
      <section className="settings-section admin-dsec">
        <h3>Skills visíveis</h3>
        <p className="settings-help">
          Herdadas do grupo (+ ajustes do próprio usuário em Configurações).
          Para ligar/desligar, configure no grupo — não há toggle por usuário.
        </p>
        <div className="cred-list admin-chips">
          {skills.map((sk) => (
            <div key={sk.name} className="cred-item">
              <span className="cred-name">{sk.name}</span>
              {!sk.enabled && <span className="badge warning">desligada pelo usuário</span>}
            </div>
          ))}
          {skills.length === 0 && <p className="muted">nenhuma skill visível</p>}
        </div>
      </section>

      {/* ── Uso (mês corrente) ───────────────────────────────────────── */}
      <section className="settings-section admin-dsec">
        <h3>Uso do mês</h3>
        <p className="settings-help">
          Chamadas, tokens e custo do mês corrente; quota restante vem do
          snapshot do engine (reservas incluídas).
        </p>
        <div className="admin-stats-row">
          <div className="admin-stat">
            <span className="t-label-caps">Chamadas</span>
            <strong className="num">{usage ? usage.calls : "—"}</strong>
          </div>
          <div className="admin-stat">
            <span className="t-label-caps">Tokens</span>
            <strong className="num">
              {usage
                ? `${(usage.input_tokens ?? 0).toLocaleString("pt-BR")} / ${(usage.output_tokens ?? 0).toLocaleString("pt-BR")}`
                : "—"}
            </strong>
          </div>
          <div className="admin-stat">
            <span className="t-label-caps">Custo</span>
            <strong className="num">{usage ? `$${Number(usage.cost_usd).toFixed(4)}` : "—"}</strong>
          </div>
          <div className="admin-stat">
            <span className="t-label-caps">Quota restante</span>
            <strong className="num">
              {quota == null
                ? "—"
                : remaining == null
                  ? "ilimitado"
                  : `$${remaining.toFixed(2)}`}
            </strong>
          </div>
        </div>
      </section>

      {/* ── Ações ────────────────────────────────────────────────────── */}
      <section className="settings-section admin-dsec">
        <h3>Ações</h3>
        <p className="settings-help">
          Revogar sessões derruba todos os logins do usuário; reset devolve
          parte da quota do mês (regra do grupo).
        </p>
        <div className="row">
          <Button variant="secondary" onClick={() => setConfirm("revoke")}>
            Revogar sessões ativas
          </Button>
          <Button variant="secondary" onClick={() => setConfirm("quota")}>
            Resetar quota do mês
          </Button>
        </div>
      </section>

      <footer className="settings-footer">
        <Button onClick={onClose}>Fechar</Button>
      </footer>

      <ConfirmDialog
        open={confirm !== null}
        destructive
        title={confirm === "revoke" ? "Revogar sessões" : "Resetar quota"}
        message={
          confirm === "revoke"
            ? `Revogar todas as sessões ativas de ${user.email}? Os dispositivos precisam autenticar de novo.`
            : `Aplicar o reset de quota do mês corrente de ${user.email}?`
        }
        confirmLabel={confirm === "revoke" ? "Revogar" : "Resetar"}
        onConfirm={() => void runConfirm()}
        onClose={() => setConfirm(null)}
      />
    </Dialog>
  );
}
