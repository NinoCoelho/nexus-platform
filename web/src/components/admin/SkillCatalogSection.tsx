// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Catálogo de skills (admin): promover a corporativa escolhendo grupos e o
// destino de cada credencial; editar acesso; rebaixar.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { catalogApi, type CatalogItem, type CredentialDecision } from "../skills/catalogApi";
import { Button } from "../Button";
import { Dialog, EmptyState, Skeleton, toast } from "../ui";

type Group = { id: string; name: string };
type Mode = "user" | "publisher" | "value";
type Draft = { mode: Mode; value: string };

export default function SkillCatalogSection() {
  const { t } = useT();
  const [items, setItems] = useState<CatalogItem[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [target, setTarget] = useState<CatalogItem | null>(null);
  const [allGroups, setAllGroups] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [creds, setCreds] = useState<Record<string, Draft>>({});
  const [demote, setDemote] = useState<CatalogItem | null>(null);
  const [demoteCreds, setDemoteCreds] = useState(false);

  const refresh = useCallback(async () => {
    setError("");
    try {
      const [i, g] = await Promise.all([catalogApi.adminList(), api<Group[]>("GET", "/admin/groups")]);
      setItems(i);
      setGroups(g);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  function open(it: CatalogItem) {
    const cur = it.groups ?? [];
    setTarget(it);
    setAllGroups(cur.includes("*"));
    setPicked(new Set(cur.filter((g) => g !== "*")));
    setCreds(Object.fromEntries(it.requires_keys.map((k) => [k, { mode: "user" as Mode, value: "" }])));
  }

  function chosenGroups(): string[] {
    return allGroups ? ["*"] : [...picked];
  }

  async function submit() {
    if (!target) return;
    const gs = chosenGroups();
    if (gs.length === 0) {
      setError(t("org.catalog.groupsRequired"));
      return;
    }
    setError("");
    try {
      if (target.tier === "org") {
        await catalogApi.setAccess(target.name, gs);
        toast(t("org.catalog.accessSaved"));
      } else {
        const decisions: CredentialDecision[] = Object.entries(creds).map(([key, d]) =>
          d.mode === "user"
            ? { key, mode: "user", source: "publisher" }
            : { key, mode: "promote", source: d.mode === "value" ? "value" : "publisher", value: d.value || undefined },
        );
        await catalogApi.promote(target.name, gs, decisions);
        toast(t("org.catalog.promoted", { name: target.name }));
      }
      setTarget(null);
      void refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const isOrg = target?.tier === "org";

  return (
    <section className="wide">
      <h2>{t("org.catalog.title")}</h2>
      <p className="settings-help" style={{ marginTop: 0 }}>{t("org.catalog.help")}</p>
      {error && <div className="banner">{error}</div>}
      {loading ? (
        <Skeleton />
      ) : items.length === 0 ? (
        <EmptyState message={t("org.catalog.empty")} />
      ) : (
        <table className="admin-table">
          <thead>
            <tr>
              <th>{t("org.catalog.skill")}</th>
              <th>{t("org.catalog.version")}</th>
              <th>{t("org.catalog.tier")}</th>
              <th>{t("org.catalog.groups")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((it) => (
              <tr key={it.name} className="admin-row">
                <td>
                  <strong>{it.name}</strong>
                  <div className="muted">{it.description}</div>
                </td>
                <td className="muted">v{it.version}</td>
                <td className="muted">
                  {it.status === "withdrawn" ? t("org.catalog.withdrawn") : t(it.tier === "org" ? "org.catalog.org" : "org.catalog.community")}
                </td>
                <td>
                  {(it.groups ?? []).map((g) => (
                    <span key={g} className="grant-chip">
                      {g === "*" ? t("org.catalog.all") : groups.find((x) => x.id === g)?.name ?? g}
                    </span>
                  ))}
                </td>
                <td className="admin-actions-cell">
                  {it.status === "published" && (
                    <Button size="compact" variant="primary" onClick={() => open(it)}>
                      {it.tier === "org" ? t("org.catalog.editAccess") : t("org.catalog.promote")}
                    </Button>
                  )}
                  {it.tier === "org" && (
                    <Button size="compact" variant="ghost" onClick={() => { setDemote(it); setDemoteCreds(false); }}>
                      {t("org.catalog.demote")}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Dialog
        open={target !== null}
        title={target ? t("org.catalog.promoteTitle", { name: target.name }) : ""}
        onClose={() => setTarget(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setTarget(null)}>{t("common.close")}</Button>
            <Button variant="primary" onClick={() => void submit()}>
              {isOrg ? t("org.catalog.save") : t("org.catalog.confirm")}
            </Button>
          </>
        }
      >
        {error && <div className="banner">{error}</div>}
        <h4>{t("org.catalog.pickGroups")}</h4>
        <label className="settings-field">
          <input type="checkbox" checked={allGroups} onChange={(e) => setAllGroups(e.target.checked)} /> {t("org.catalog.all")}
        </label>
        {!allGroups &&
          groups.map((g) => (
            <label key={g.id} className="settings-field">
              <input
                type="checkbox"
                checked={picked.has(g.id)}
                onChange={(e) => {
                  const n = new Set(picked);
                  if (e.target.checked) n.add(g.id);
                  else n.delete(g.id);
                  setPicked(n);
                }}
              />{" "}
              {g.name}
            </label>
          ))}

        {!isOrg && target && (
          <>
            <h4>{t("org.catalog.creds")}</h4>
            {target.requires_keys.length === 0 && <p className="muted">{t("org.catalog.noCreds")}</p>}
            {target.requires_keys.map((k) => {
              const d = creds[k] ?? { mode: "user" as Mode, value: "" };
              const set = (p: Partial<Draft>) => setCreds({ ...creds, [k]: { ...d, ...p } });
              return (
                <div key={k} className="settings-field">
                  <span className="mono">{k}</span>
                  <select className="input" value={d.mode} onChange={(e) => set({ mode: e.target.value as Mode })}>
                    <option value="user">{t("org.catalog.credUser")}</option>
                    <option value="publisher">{t("org.catalog.credPublisher")}</option>
                    <option value="value">{t("org.catalog.credValue")}</option>
                  </select>
                  {d.mode === "value" && (
                    <input
                      className="input"
                      type="password"
                      autoComplete="off"
                      placeholder={t("org.catalog.valuePlaceholder")}
                      value={d.value}
                      onChange={(e) => set({ value: e.target.value })}
                    />
                  )}
                </div>
              );
            })}
          </>
        )}
      </Dialog>

      <Dialog
        open={demote !== null}
        title={t("org.catalog.demote")}
        onClose={() => setDemote(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setDemote(null)}>{t("common.close")}</Button>
            <Button
              variant="destructive"
              onClick={() => {
                if (!demote) return;
                const name = demote.name;
                setDemote(null);
                void catalogApi
                  .demote(name, demoteCreds)
                  .then(() => { toast(t("org.catalog.demoted", { name })); return refresh(); })
                  .catch((e) => setError(errorMessage(e)));
              }}
            >
              {t("org.catalog.demote")}
            </Button>
          </>
        }
      >
        <p>{demote?.name}</p>
        <label className="settings-field">
          <input type="checkbox" checked={demoteCreds} onChange={(e) => setDemoteCreds(e.target.checked)} />{" "}
          {t("org.catalog.demoteCreds")}
        </label>
      </Dialog>
    </section>
  );
}
