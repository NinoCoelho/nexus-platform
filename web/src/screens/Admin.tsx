import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import "../styles/admin.css";
import type { UserRow } from "../types";
import UsersSection from "../components/admin/UsersSection";
import GroupsSection from "../components/admin/GroupsSection";
import SessionsSection from "../components/admin/SessionsSection";
import OrgCredentialsSection from "../components/admin/OrgCredentialsSection";
import DevicesSection from "../components/admin/DevicesSection";
import ModelsSection from "../components/admin/ModelsSection";
import ProvidersSection from "../components/admin/ProvidersSection";
import StrategiesSection from "../components/admin/StrategiesSection";
import RoutingSection from "../components/admin/RoutingSection";
import UsageSection from "../components/admin/UsageSection";
import WorkersSection from "../components/admin/WorkersSection";
import IdentitySection from "../components/admin/IdentitySection";
import SharepointSection from "../components/admin/SharepointSection";

/** Índice do caderno: seções agrupadas por assunto (ids = hash #/admin/<id>). */
const NAV_GROUPS = [
  {
    title: "Pessoas",
    tabs: [
      { id: "users", label: "Usuários" },
      { id: "groups", label: "Grupos" },
      { id: "sessions", label: "Sessões" },
      { id: "devices", label: "Dispositivos" },
    ],
  },
  {
    title: "Plataforma",
    tabs: [
      { id: "models-router", label: "Modelos & provedores" },
      { id: "routing", label: "Roteamento" },
      { id: "credentials", label: "Credenciais org" },
      { id: "workers", label: "Workers" },
    ],
  },
  {
    title: "Empresa",
    tabs: [
      { id: "identity", label: "Identidade (Entra ID)" },
      { id: "sharepoint", label: "SharePoint" },
    ],
  },
  {
    title: "Consumo",
    tabs: [{ id: "usage", label: "Uso & Quota" }],
  },
] as const;

const TABS = NAV_GROUPS.flatMap((g) => [...g.tabs] as { id: string; label: string }[]);

type AdminTab = (typeof NAV_GROUPS)[number]["tabs"][number]["id"];

/** Lê a sub-aba ativa do location.hash (#/admin/<id>); default: usuários. */
function tabFromHash(): AdminTab {
  const id = /^#\/admin\/([a-z-]+)/.exec(window.location.hash)?.[1];
  return TABS.some((t) => t.id === id) ? (id as AdminTab) : "users";
}

/** Shell do Admin: sub-nav por hash + render da seção ativa. Os usuários
 * ficam AQUI (fonte única): UsersSection (associação no UserDialog) e
 * GroupsSection (membros no GroupDialog) pedem refetch após mover membro —
 * as duas listas precisam refletir a mesma associação. */
export default function Admin() {
  const [tab, setTab] = useState<AdminTab>(tabFromHash);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [usersLoading, setUsersLoading] = useState(true);
  const [usersError, setUsersError] = useState("");

  const refreshUsers = useCallback(async () => {
    setUsersError("");
    try {
      setUsers(await api<UserRow[]>("GET", "/admin/users"));
    } catch (e) {
      setUsersError(String(e));
    } finally {
      setUsersLoading(false);
    }
  }, []);
  useEffect(() => {
    void refreshUsers();
  }, [refreshUsers]);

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
    <div className="admin admin-shell">
      <nav className="admin-nav" aria-label="Seções do admin">
        <h1 className="admin-nav-title">Administração</h1>
        {NAV_GROUPS.map((g) => (
          <div key={g.title} className="admin-nav-group">
            <span className="admin-nav-label">{g.title}</span>
            {g.tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                className={`admin-nav-item ${tab === t.id ? "active" : ""}`}
                aria-current={tab === t.id ? "page" : undefined}
                onClick={() => selectTab(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
        ))}
      </nav>

      <div className="admin-content">
      {tab === "users" && (
        <UsersSection
          users={users}
          loading={usersLoading}
          error={usersError}
          onRefreshUsers={() => void refreshUsers()}
        />
      )}
      {tab === "groups" && (
        <GroupsSection
          users={users}
          usersLoading={usersLoading}
          onRefreshUsers={() => void refreshUsers()}
        />
      )}
      {tab === "sessions" && <SessionsSection users={users} />}
      {tab === "credentials" && <OrgCredentialsSection users={users} />}
      {tab === "devices" && <DevicesSection users={users} />}
      {tab === "models-router" && (
        <>
          <ModelsSection />
          <ProvidersSection />
          <StrategiesSection />
        </>
      )}
      {tab === "routing" && <RoutingSection />}
      {tab === "usage" && <UsageSection users={users} />}
      {tab === "workers" && <WorkersSection users={users} />}
      {tab === "identity" && <IdentitySection users={users} onRefreshUsers={() => void refreshUsers()} />}
      {tab === "sharepoint" && <SharepointSection />}
      </div>
    </div>
  );
}
