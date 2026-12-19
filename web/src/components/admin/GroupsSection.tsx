// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Grupos (ex-"Planos") — um padrão: toolbar (busca + "Novo grupo"),
// tabela clicável (linha abre o GroupDialog; sem edição inline nem linha
// expansível). Configuração completa (geral, membros, skills) mora no
// diálogo da entidade.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtNumber, useT } from "../../i18n";
import type { GroupRow, UserRow } from "../../types";
import { Button } from "../Button";
import { EmptyState, Skeleton } from "../ui";
import GroupDialog from "./GroupDialog";
import { fmtListDate } from "./UsersSection";

export default function GroupsSection({
  users,
  usersLoading,
  onRefreshUsers,
}: {
  users: UserRow[];
  usersLoading: boolean;
  /** Membros mudaram nos diálogos — o Admin revalida a lista de usuários. */
  onRefreshUsers: () => void;
}) {
  const { t } = useT();
  const [groups, setGroups] = useState<GroupRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  /** null = criação; GroupRow = edição. */
  const [dialog, setDialog] = useState<{ group: GroupRow | null } | null>(null);
  // Contagem de skills explicitamente ligadas por grupo (enabled=1).
  const [skillCounts, setSkillCounts] = useState<Record<string, number>>({});

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        const gs = await api<GroupRow[]>("GET", "/admin/groups");
        setGroups(gs);
        // Para a coluna "skills ligadas": um GET por grupo (deployment
        // single-owner — N pequeno por construção).
        const pairs = await Promise.allSettled(
          gs.map(
            async (g) =>
              [g.id, await api<Record<string, boolean>>("GET", `/admin/groups/${g.id}/skills`)] as const,
          ),
        );
        const counts: Record<string, number> = {};
        for (const p of pairs) {
          if (p.status === "fulfilled") {
            counts[p.value[0]] = Object.values(p.value[1]).filter(Boolean).length;
          }
        }
        setSkillCounts(counts);
      } catch (e) {
        setError(errorMessage(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () => groups.filter((g) => !term || g.name.toLowerCase().includes(term)),
    [groups, term],
  );

  const memberCount = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const u of users) if (u.group_id) counts[u.group_id] = (counts[u.group_id] ?? 0) + 1;
    return counts;
  }, [users]);

  return (
    <section className="wide">
      <h2>{t("org.groups.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.groups.searchPh")}
          value={search}
          aria-label={t("org.groups.searchAria")}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Button variant="primary" size="compact" onClick={() => setDialog({ group: null })}>
          {t("org.groups.new")}
        </Button>
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          message={groups.length === 0 ? t("org.groups.emptyNone") : t("org.groups.emptySearch")}
          action={groups.length === 0 ? { label: t("org.groups.new"), onClick: () => setDialog({ group: null }) } : undefined}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.common.name")}</th>
              <th>{t("org.groups.colMembers")}</th>
              <th>{t("org.groups.colQuota")}</th>
              <th>{t("org.groups.colGate")}</th>
              <th>{t("org.groups.colSkills")}</th>
              <th>{t("org.groups.colCreated")}</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((g) => (
              <tr
                key={g.id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.groups.openAria", { name: g.name })}
                onClick={() => setDialog({ group: g })}
                onKeyDown={(e) => e.key === "Enter" && setDialog({ group: g })}
              >
                <td>
                  <strong>{g.name}</strong>
                </td>
                <td className="num">{usersLoading ? "…" : (memberCount[g.id] ?? 0)}</td>
                <td>{g.quota_monthly_usd == null ? <span className="muted">{t("org.groups.unlimited")}</span> : t("org.groups.perMonth", { amount: fmtNumber(g.quota_monthly_usd, { style: "currency", currency: "USD", minimumFractionDigits: 0, maximumFractionDigits: 2 }) })}</td>
                <td>{g.gate_weekly_pct}%</td>
                <td className="num">{skillCounts[g.id] ?? 0}</td>
                <td className="muted">{fmtListDate(g.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {dialog !== null && (
        <GroupDialog
          group={dialog.group}
          groups={groups}
          users={users}
          onClose={() => setDialog(null)}
          onGroupsChanged={() => void refresh()}
          onUsersChanged={onRefreshUsers}
        />
      )}
    </section>
  );
}
