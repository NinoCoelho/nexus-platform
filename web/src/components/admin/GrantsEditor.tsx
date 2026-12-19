// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Editor de grants de uma credencial org: quem pode resolvê-la.
//
// Mostra os grants agrupados por tipo (usuário / grupo / skill) com o nome
// legível e permite adicionar escolhendo de uma lista pesquisável — nada de
// digitar id de grupo ou nome de skill à mão.

import { useEffect, useMemo, useState } from "react";
import { Layers, User, Wrench, X, Plus, AlertTriangle } from "lucide-react";

import { api } from "../../api";
import { useT } from "../../i18n";
import type { UserRow } from "../../types";

export type GrantType = "user" | "plan" | "skill";
export type Grant = { subject_type: GrantType; subject_id: string };

type Option = { id: string; label: string; hint?: string };

const TYPES: GrantType[] = ["user", "plan", "skill"];
const ICON = { user: User, plan: Layers, skill: Wrench } as const;

// Universo de grupos/skills — estático o bastante para buscar uma vez por sessão.
let universeCache: { groups: Option[]; skills: Option[] } | null = null;

function useUniverse() {
  const [data, setData] = useState(universeCache ?? { groups: [], skills: [] });
  useEffect(() => {
    if (universeCache) return;
    let alive = true;
    Promise.allSettled([
      api<{ id: string; name: string }[]>("GET", "/admin/groups"),
      api<{ skills: { name: string }[] }>("GET", "/api/skills"),
    ]).then(([g, s]) => {
      const next = {
        groups: g.status === "fulfilled" ? g.value.map((x) => ({ id: x.id, label: x.name })) : [],
        skills: s.status === "fulfilled" ? s.value.skills.map((x) => ({ id: x.name, label: x.name })) : [],
      };
      if (g.status === "fulfilled" && s.status === "fulfilled") universeCache = next;
      if (alive) setData(next);
    });
    return () => { alive = false; };
  }, []);
  return data;
}

export function GrantsEditor({
  grants,
  users,
  onChange,
}: {
  grants: Grant[];
  users: UserRow[];
  onChange: (next: Grant[]) => void;
}) {
  const { t } = useT();
  const { groups, skills } = useUniverse();
  const [type, setType] = useState<GrantType>("user");
  const [q, setQ] = useState("");

  const options = useMemo<Record<GrantType, Option[]>>(
    () => ({
      user: users.map((u) => ({ id: u.id, label: u.email })),
      plan: groups,
      skill: skills,
    }),
    [users, groups, skills],
  );

  const labelOf = (g: Grant) => options[g.subject_type].find((o) => o.id === g.subject_id)?.label ?? g.subject_id;
  const has = (g: Grant) => grants.some((x) => x.subject_type === g.subject_type && x.subject_id === g.subject_id);

  const term = q.trim().toLowerCase();
  const candidates = options[type].filter(
    (o) => !has({ subject_type: type, subject_id: o.id }) && (!term || o.label.toLowerCase().includes(term)),
  );
  // skill pode não estar no catálogo ainda (credencial criada antes da skill)
  const custom =
    type === "skill" && term && !options.skill.some((o) => o.id.toLowerCase() === term) && !has({ subject_type: "skill", subject_id: q.trim() })
      ? q.trim()
      : "";

  useEffect(() => { setQ(""); }, [type]);

  function add(id: string) {
    onChange([...grants, { subject_type: type, subject_id: id }]);
    setQ("");
  }

  const kindLabel = t(`org.creds.group.${type}`).toLowerCase();

  return (
    <div className="grants">
      <div className="grants-head">
        <h4>{t("org.creds.grantedTo")} <span className="muted">({grants.length})</span></h4>
      </div>

      {grants.length === 0 ? (
        <p className="grants-warn" role="status">
          <AlertTriangle size={14} /> {t("org.creds.warnNobody")}
        </p>
      ) : (
        <div className="grants-groups">
          {TYPES.map((tp) => {
            const list = grants.filter((g) => g.subject_type === tp);
            if (list.length === 0) return null;
            const Icon = ICON[tp];
            return (
              <div key={tp} className="grants-group">
                <span className="grants-group-label">{t(`org.creds.group.${tp}`)}</span>
                <div className="grants-chips">
                  {list.map((g) => (
                    <span key={g.subject_id} className={`grant-pill ${tp}`}>
                      <Icon size={12} aria-hidden />
                      <span className="grant-pill-label">{labelOf(g)}</span>
                      <button
                        type="button"
                        className="grant-pill-x"
                        title={t("org.creds.removeGrantTitle")}
                        aria-label={t("org.creds.removeGrantAria", { name: labelOf(g) })}
                        onClick={() => onChange(grants.filter((x) => x !== g))}
                      >
                        <X size={12} />
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="grants-add">
        <span className="grants-group-label">{t("org.creds.addAccess")}</span>
        <div className="grants-seg" role="tablist" aria-label={t("org.creds.grantTypeAria")}>
          {TYPES.map((tp) => {
            const Icon = ICON[tp];
            return (
              <button
                key={tp}
                type="button"
                role="tab"
                aria-selected={type === tp}
                className={type === tp ? "active" : ""}
                onClick={() => setType(tp)}
              >
                <Icon size={13} aria-hidden /> {t(`org.creds.group.${tp}`)}
              </button>
            );
          })}
        </div>
        <input
          className="grants-search"
          value={q}
          placeholder={t("org.creds.pickSearch", { kind: kindLabel })}
          aria-label={t("org.creds.pickSearch", { kind: kindLabel })}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter") return;
            e.preventDefault();
            if (candidates.length === 1) add(candidates[0].id);
            else if (custom && candidates.length === 0) add(custom);
          }}
        />
        <ul className="grants-options">
          {candidates.slice(0, 50).map((o) => (
            <li key={o.id}>
              <button type="button" onClick={() => add(o.id)}>
                <span className="grants-opt-label">{o.label}</span>
                <span className="grants-opt-add"><Plus size={13} /> {t("org.creds.pickAdd")}</span>
              </button>
            </li>
          ))}
          {custom && (
            <li>
              <button type="button" onClick={() => add(custom)}>
                <span className="grants-opt-label">{t("org.creds.pickUse", { name: custom })}</span>
                <span className="grants-opt-add"><Plus size={13} /> {t("org.creds.pickAdd")}</span>
              </button>
            </li>
          )}
          {candidates.length === 0 && !custom && <li className="muted grants-empty">{t("org.creds.pickNone")}</li>}
        </ul>
      </div>
    </div>
  );
}

/** Resumo por tipo para a tabela: "2 usuários · 1 grupo". */
export function grantSummary(grants: Grant[], t: ReturnType<typeof useT>["t"]): string {
  const n = (tp: GrantType) => grants.filter((g) => g.subject_type === tp).length;
  const parts: string[] = [];
  if (n("user")) parts.push(t("org.creds.summaryUsers", { n: n("user") }));
  if (n("plan")) parts.push(t("org.creds.summaryGroups", { n: n("plan") }));
  if (n("skill")) parts.push(t("org.creds.summarySkills", { n: n("skill") }));
  return parts.join(" · ");
}
