// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { useT, errorMessage, type I18nKey } from "../i18n";
import "../styles/admin.css";
import type { UserRow } from "../types";
import UsersSection from "../components/admin/UsersSection";
import GroupsSection from "../components/admin/GroupsSection";
import SessionsSection from "../components/admin/SessionsSection";
import OrgCredentialsSection from "../components/admin/OrgCredentialsSection";
import SkillCatalogSection from "../components/admin/SkillCatalogSection";
import DevicesSection from "../components/admin/DevicesSection";
import ModelsSection from "../components/admin/ModelsSection";
import LocalModels from "../components/local-models/LocalModels";
import ProvidersSection from "../components/admin/ProvidersSection";
import StrategiesSection from "../components/admin/StrategiesSection";
import RoutingSection from "../components/admin/RoutingSection";
import UsageSection from "../components/admin/UsageSection";
import WorkersSection from "../components/admin/WorkersSection";
import BrandingSection from "../components/admin/BrandingSection";
import VoiceSection from "../components/admin/VoiceSection";
import PlatformDefaultsSection from "../components/admin/PlatformDefaultsSection";
import IdentitySection from "../components/admin/IdentitySection";
import GoogleAdminSection from "../components/admin/GoogleSection";
import M365AdminSection from "../components/admin/M365Section";
import OffboardingSection from "../components/admin/OffboardingSection";
import EventQueue from "../components/events/EventQueue";
import SharepointSection from "../components/admin/SharepointSection";
import { isStandalone, shows } from "../edition";
import AdminSearch, { revealSetting } from "../components/admin/AdminSearch";
import type { AdminSearchEntry } from "../components/admin/adminSearchIndex";
import ConnectionsSection from "../components/admin/ConnectionsSection";
import AgentsSection from "../components/admin/AgentsSection";
import BackupSection from "../components/admin/BackupSection";
import HeartbeatPanel from "../components/heartbeat/HeartbeatPanel";
import DreamPanel from "../components/dream/DreamPanel";
import PushPanel from "../components/mind/PushPanel";
import "../components/heartbeat/heartbeat.css";
import "../components/dream/dream.css";
import "../styles/mente.css";

/** Notebook index: sections grouped by subject (ids = hash #/admin/<id>). */
const NAV_GROUPS = [
  {
    title: "org.nav.people",
    tabs: [
      { id: "users", label: "org.nav.users" },
      { id: "groups", label: "org.nav.groups" },
      { id: "sessions", label: "org.nav.sessions" },
      { id: "devices", label: "org.nav.devices" },
    ],
  },
  {
    title: "org.nav.platform",
    tabs: [
      { id: "models-router", label: "org.nav.models" },
      { id: "routing", label: "org.nav.routing" },
      { id: "credentials", label: "org.nav.credentials" },
      { id: "connections", label: "org.nav.connections" },
      { id: "skill-catalog", label: "org.nav.skillCatalog" },
      { id: "workers", label: "org.nav.workers" },
      { id: "voice", label: "org.nav.voice" },
      { id: "branding", label: "org.nav.branding" },
      { id: "defaults", label: "org.nav.defaults" },
    ],
  },
  {
    title: "org.nav.company",
    tabs: [
      { id: "identity", label: "org.nav.identity" },
      { id: "sharepoint", label: "org.nav.sharepoint" },
      { id: "m365", label: "org.nav.m365" },
      { id: "google", label: "org.nav.google" },
      { id: "offboarding", label: "org.nav.offboarding" },
      { id: "event-queue", label: "org.nav.eventQueue" },
    ],
  },
  {
    title: "org.nav.system",
    tabs: [
      { id: "backup", label: "org.nav.backup" },
      { id: "agents", label: "org.nav.agents" },
      { id: "heartbeat", label: "org.nav.heartbeat" },
      { id: "dreams", label: "org.nav.dreams" },
      { id: "alerts", label: "org.nav.alerts" },
    ],
  },
  {
    title: "org.nav.consumption",
    tabs: [{ id: "usage", label: "org.nav.usage" }],
  },
] as const;

const TABS = NAV_GROUPS.flatMap((g) => [...g.tabs] as { id: string; label: I18nKey }[]);

type AdminTab = (typeof NAV_GROUPS)[number]["tabs"][number]["id"];

/** Reads the active sub-tab from location.hash (#/admin/<id>); default: users. */
function tabFromHash(): AdminTab {
  const id = /^#\/admin\/([a-z-]+)/.exec(window.location.hash)?.[1];
  return TABS.some((t) => t.id === id && shows("admin", t.id)) ? (id as AdminTab) : isStandalone() ? "models-router" : "users";
}

/** Admin shell: hash sub-nav + rendering of the active section. Users
 * live HERE (single source): UsersSection (membership in UserDialog) and
 * GroupsSection (members in GroupDialog) request a refetch after moving a member —
 * both lists must reflect the same membership. */
export default function Admin() {
  const { t } = useT();
  const [tab, setTab] = useState<AdminTab>(tabFromHash);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [usersLoading, setUsersLoading] = useState(true);
  const [usersError, setUsersError] = useState("");
  const [catalog, setCatalog] = useState(0); // local models change the lists of models and providers

  const refreshUsers = useCallback(async () => {
    setUsersError("");
    try {
      setUsers(await api<UserRow[]>("GET", "/admin/users"));
    } catch (e) {
      setUsersError(errorMessage(e));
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
      <nav className="admin-nav" aria-label={t("org.nav.aria")}>
        <h1 className="admin-nav-title">{t(isStandalone() ? "shell.nav.system" : "org.nav.title")}</h1>
        <AdminSearch
          onPick={(e: AdminSearchEntry) => {
            selectTab(e.tab as AdminTab);
            if (e.anchor) revealSetting(e.anchor);
          }}
        />
        {NAV_GROUPS.filter((g) => g.tabs.some((tb) => shows("admin", tb.id))).map((g) => (
          <div key={g.title} className="admin-nav-group">
            <span className="admin-nav-label">{t(g.title)}</span>
            {g.tabs.filter((tb) => shows("admin", tb.id)).map((tb) => (
              <button
                key={tb.id}
                type="button"
                className={`admin-nav-item ${tab === tb.id ? "active" : ""}`}
                aria-current={tab === tb.id ? "page" : undefined}
                onClick={() => selectTab(tb.id)}
              >
                {t(tb.label)}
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
      {tab === "connections" && <ConnectionsSection />}
      {tab === "skill-catalog" && <SkillCatalogSection />}
      {tab === "devices" && <DevicesSection users={users} />}
      {tab === "models-router" && (
        <>
          {isStandalone() && <LocalModels onChange={() => setCatalog((n) => n + 1)} />}
          <ModelsSection key={`m${catalog}`} />
          <ProvidersSection key={`p${catalog}`} />
          <StrategiesSection />
        </>
      )}
      {tab === "routing" && <RoutingSection />}
      {tab === "usage" && <UsageSection users={users} />}
      {tab === "workers" && <WorkersSection users={users} />}
      {tab === "voice" && <VoiceSection />}
      {tab === "branding" && <BrandingSection />}
      {tab === "defaults" && <PlatformDefaultsSection />}
      {tab === "identity" && <IdentitySection users={users} onRefreshUsers={() => void refreshUsers()} />}
      {tab === "sharepoint" && <SharepointSection />}
      {tab === "m365" && <M365AdminSection />}
      {tab === "google" && <GoogleAdminSection />}
      {tab === "offboarding" && <OffboardingSection users={users} onRefreshUsers={() => void refreshUsers()} />}
      {tab === "event-queue" && <EventQueue admin />}
      {tab === "backup" && <BackupSection />}
      {tab === "agents" && <AgentsSection />}
      {tab === "heartbeat" && <HeartbeatPanel />}
      {tab === "dreams" && <DreamPanel />}
      {tab === "alerts" && <PushPanel />}
      </div>
    </div>
  );
}
