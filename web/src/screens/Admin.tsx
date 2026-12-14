import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import "../styles/admin.css";
import UsersSection, { type UserRow } from "../components/admin/UsersSection";
import GroupsSection from "../components/admin/GroupsSection";
import SessionsSection from "../components/admin/SessionsSection";
import OrgCredentialsSection from "../components/admin/OrgCredentialsSection";
import DevicesSection from "../components/admin/DevicesSection";
import ModelsSection from "../components/admin/ModelsSection";
import RouterSection from "../components/admin/RouterSection";
import UsageSection from "../components/admin/UsageSection";
import WorkersSection from "../components/admin/WorkersSection";

const TABS = [
  { id: "users", label: "Usuários" },
  { id: "groups", label: "Grupos" },
  { id: "sessions", label: "Sessões" },
  { id: "credentials", label: "Credenciais org" },
  { id: "devices", label: "Dispositivos" },
  { id: "models-router", label: "Modelos & Router" },
  { id: "usage", label: "Uso & Quota" },
  { id: "workers", label: "Workers" },
] as const;

type AdminTab = (typeof TABS)[number]["id"];

/** Lê a sub-aba ativa do location.hash (#/admin/<id>); default: usuários. */
function tabFromHash(): AdminTab {
  const id = /^#\/admin\/([a-z-]+)/.exec(window.location.hash)?.[1];
  return TABS.some((t) => t.id === id) ? (id as AdminTab) : "users";
}

/** Shell do Admin: sub-nav por hash + render da seção ativa. Os dados
 * compartilhados (ex.: users) ficam aqui e descem por props. */
export default function Admin() {
  const [tab, setTab] = useState<AdminTab>(tabFromHash);
  const [users, setUsers] = useState<UserRow[]>([]);

  useEffect(() => {
    let cancelled = false;
    api<UserRow[]>("GET", "/admin/users").then(
      (rows) => { if (!cancelled) setUsers(rows); },
      () => { /* sem tratamento — a seção mostra tabela vazia */ },
    );
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const onHashChange = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const selectTab = useCallback((id: AdminTab) => {
    setTab(id);
    window.location.hash = `#/admin/${id}`;
  }, []);

  return (
    <div className="admin">
      <nav className="tabs admin-tabs" aria-label="Seções do admin">
        {TABS.map((t) => (
          <button
            key={t.id}
            className={`tab ${tab === t.id ? "active" : ""}`}
            onClick={() => selectTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {tab === "users" && <UsersSection users={users} />}
      {tab === "groups" && <GroupsSection />}
      {tab === "sessions" && <SessionsSection />}
      {tab === "credentials" && <OrgCredentialsSection />}
      {tab === "devices" && <DevicesSection />}
      {tab === "models-router" && (
        <>
          <ModelsSection />
          <RouterSection />
        </>
      )}
      {tab === "usage" && <UsageSection />}
      {tab === "workers" && <WorkersSection />}
    </div>
  );
}
