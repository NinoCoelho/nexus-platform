// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  Search,
  History,
  CalendarDays,
  Database,
  Columns3,
  Workflow,
  LayoutDashboard,
  Brain,
  Lightbulb,
  ArchiveRestore,
  Users,
  MessageSquare,
  Monitor,
  Moon,
  ShieldCheck,
  Sun,
  FolderOpen,
  Library,
  Menu,
  Settings,
  LogOut,
  RefreshCw,
  FileText,
} from "lucide-react";
import { ApiError, api, getToken, setToken } from "./api";
import type { Me } from "./types";
import { setThemeSetting, useThemeEffect, useThemeSetting, type ThemeSetting } from "./styles/theme";
import { SettingsDialog } from "./components/SettingsDialog";
import { CommandPalette, useCommandPaletteShortcut } from "./components/CommandPalette";
import { resolvedTheme } from "./styles/theme";
import { AuthScreen } from "./screens/Auth";
import Chat from "./screens/Chat";
import Vault from "./screens/Vault";
import Kanban from "./screens/Kanban";
import Workflows from "./screens/Workflows";
import { ApprovalBanner } from "./components/satellite/ApprovalBanner";
import { OPEN_DASHBOARD_EVENT } from "./components/dashboards/PublishWidgetDialog";
import { featureAllowed, type EngineConfig } from "./components/settings/common";
import Calendar from "./screens/Calendar";
import { stashVaultLink, takeVaultLink } from "./vaultLink";
// Apps (panel, charts, tables) is heavy: only downloaded when the user opens the screen.
const Apps = lazy(() => import("./screens/Apps"));
const Dashboards = lazy(() => import("./screens/Dashboards"));
const Handover = lazy(() => import("./screens/Handover"));
const Collab = lazy(() => import("./screens/Collab"));
import Admin from "./screens/Admin";
import Sessions from "./screens/Sessions";
import Knowledge from "./screens/Knowledge";
import { OPEN_KB_EVENT } from "./components/kb/KbLink";
import { applyAccountLanguage, fmtCurrency, useT } from "./i18n";
import { toast } from "./components/ui";
import { m365ErrorKey } from "./components/settings/sections/M365Section";
// Mind (graphs, heartbeat, dreams) is heavy: only downloaded on open.
const Mente = lazy(() => import("./screens/Mente"));
const SuggestionsInbox = lazy(() => import("./components/suggestions/SuggestionsInbox"));
import { useSuggestionCount } from "./components/suggestions/SuggestionsInbox";
import { usePlatformVersion, versionLabel, type PlatformVersionInfo } from "./hooks/usePlatformVersion";
import { ReleaseNotesDialog } from "./components/admin/ReleaseNotesDialog";
import { useCollabNews } from "./hooks/useCollabNews";
import { NotificationsProvider } from "./components/notifications/NotificationsProvider";
import { NotificationsHeader } from "./components/notifications/NotificationsHeader";
import { dashboardSlug } from "./components/dashboards/model";
// Dashboard viewer (/d/<slug>): full screen, no shell, works without a session.
const DashboardViewer = lazy(() => import("./components/dashboards/DashboardViewer"));

type View =
  | "loading"
  | "auth"
  | "chat"
  | "sessions"
  | "vault"
  | "kb"
  | "calendar"
  | "kanban"
  | "workflows"
  | "dashboards"
  | "apps"
  | "mente"
  | "suggestions"
  | "handover"
  | "collab"
  | "admin";

const NAV: { id: View; icon: React.ReactNode }[] = [
  { id: "chat", icon: <MessageSquare size={16} /> },
  { id: "sessions", icon: <History size={16} /> },
  { id: "vault", icon: <FolderOpen size={16} /> },
  { id: "kb", icon: <Library size={16} /> },
  { id: "calendar", icon: <CalendarDays size={16} /> },
  { id: "kanban", icon: <Columns3 size={16} /> },
  { id: "workflows", icon: <Workflow size={16} /> },
  { id: "dashboards", icon: <LayoutDashboard size={16} /> },
  { id: "apps", icon: <Database size={16} /> },
  { id: "mente", icon: <Brain size={16} /> },
  { id: "suggestions", icon: <Lightbulb size={16} /> },
  { id: "handover", icon: <ArchiveRestore size={16} /> },
  { id: "collab", icon: <Users size={16} /> },
];

const NAV_KEYS = {
  chat: "shell.nav.chat",
  sessions: "shell.nav.sessions",
  vault: "shell.nav.vault",
  kb: "shell.nav.kb",
  calendar: "shell.nav.calendar",
  kanban: "shell.nav.kanban",
  workflows: "shell.nav.workflows",
  dashboards: "shell.nav.dashboards",
  apps: "shell.nav.apps",
  mente: "shell.nav.mente",
  suggestions: "shell.nav.suggestions",
  handover: "shell.nav.handover",
  collab: "shell.nav.collab",
  admin: "shell.nav.admin",
} as const;

const SIDEBAR_KEY = "nxp-sidebar-w";
const COLLAPSED_KEY = "nxp-sidebar-collapsed";

export default function App() {
  const slug = dashboardSlug(window.location.pathname);
  if (slug) return <Suspense fallback={null}><DashboardViewer slug={slug} /></Suspense>;
  return <Shell />;
}

function Shell() {
  const { t } = useT();
  const [view, setView] = useState<View>("loading");
  const [workflowsAllowed, setWorkflowsAllowed] = useState(false);
  const [dashboardsAllowed, setDashboardsAllowed] = useState(false);
  const [pendingDashboard, setPendingDashboard] = useState<string | null>(null);
  // "Abrir dashboard" do toast de Publicar em dashboard (widget de app).
  useEffect(() => {
    const h = (e: Event) => { setPendingDashboard(String((e as CustomEvent).detail)); setView("dashboards"); };
    window.addEventListener(OPEN_DASHBOARD_EVENT, h);
    return () => window.removeEventListener(OPEN_DASHBOARD_EVENT, h);
  }, []);
  const [satelliteAllowed, setSatelliteAllowed] = useState(false);
  // Handover menu item: only while the user holds at least one active handover grant.
  const [handoverCount, setHandoverCount] = useState(0);
  // Unread items in the cross-user inbox (assignments, access requests); polled while signed in.
  const signedIn = view !== "loading" && view !== "auth";
  // Group permission (can_workflows): hides the menu item when not granted.
  useEffect(() => {
    if (!signedIn) return;
    api<EngineConfig>("GET", "/api/config")
      .then((c) => {
        setWorkflowsAllowed(featureAllowed(c, "can_workflows"));
        setDashboardsAllowed(featureAllowed(c, "can_dashboards"));
        setSatelliteAllowed(featureAllowed(c, "can_satellite"));
      })
      .catch(() => { setWorkflowsAllowed(false); setDashboardsAllowed(false); setSatelliteAllowed(false); });
    api<{ grants: unknown[] }>("GET", "/api/handover/grants")
      .then((r) => setHandoverCount(r.grants.length))
      .catch(() => setHandoverCount(0));
  }, [signedIn]);
  const [me, setMe] = useState<Me | null>(null);
  const openCollab = useCallback(() => setView("collab"), []);
  const collab = useCollabNews(signedIn, me?.email ?? "", openCollab);
  // Account language (null = follow the browser) applies as soon as the profile arrives.
  useEffect(() => { if (me) applyAccountLanguage(me.language ?? null); }, [me]);
  const [acceptToken, setAcceptToken] = useState<string | null>(null);
  const [resetToken, setResetToken] = useState<string | null>(null);
  const [collapsedPref, setCollapsed] = useState(() => localStorage.getItem(COLLAPSED_KEY) === "1");
  // Narrow screens (≤620px) always collapse the rail — the saved preference
  // volta a valer quando a janela alarga.
  const narrow = useNarrow(620);
  const collapsed = collapsedPref || narrow;
  const [sidebarW, setSidebarW] = useState(() => Number(localStorage.getItem(SIDEBAR_KEY)) || 240);
  const dragRef = useRef<{ startX: number; startW: number } | null>(null);

  useThemeEffect();
  useThemeSetting(); // re-renders the shell when the theme changes (e.g. in Settings)

  const suggestionCount = useSuggestionCount(me !== null, view);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Platform version (master only): notice + update button next to the admin
  // nav item. Polling — including the restart window — lives in usePlatformVersion.
  const { info: versionInfo, requestUpdate } = usePlatformVersion();
  const [updateState, setUpdateState] = useState<"idle" | "running" | "done" | "failed">("idle");
  const [notesOpen, setNotesOpen] = useState(false);
  const versionAtStart = useRef<string | null>(null);
  const seenUpdating = useRef(false);
  const startUpdate = useCallback(async () => {
    if (updateState === "running") return;
    versionAtStart.current = versionInfo?.current ?? null;
    seenUpdating.current = versionInfo?.updating === true;
    setUpdateState("running");
    try {
      await requestUpdate();
    } catch (e) {
      // 409 = an update is already running server-side; anything else failed to start.
      if (e instanceof ApiError && e.status === 409) seenUpdating.current = true;
      else setUpdateState("failed");
    }
  }, [updateState, versionInfo, requestUpdate]);
  // Final state by version comparison once the flag clears (server back from the
  // restart): a new SHA = success; unchanged = failed/rollback. Stale pre-click
  // snapshots are skipped until the flag or the version actually moves.
  useEffect(() => {
    if (updateState !== "running" || !versionInfo) return;
    if (versionInfo.updating) {
      seenUpdating.current = true;
      return;
    }
    const changed = versionInfo.current != null && versionInfo.current !== versionAtStart.current;
    if (!seenUpdating.current && !changed) return;
    setUpdateState(changed || !versionInfo.update_available ? "done" : "failed");
  }, [updateState, versionInfo]);
  // Terminal statuses auto-dismiss so the notice goes back to its idle form.
  useEffect(() => {
    if (updateState !== "done" && updateState !== "failed") return;
    const id = window.setTimeout(() => setUpdateState("idle"), 15000);
    return () => window.clearTimeout(id);
  }, [updateState]);
  // Session chosen on the Sessions screen to open in Chat — consumed via
  // openSessionId, with onConsumedOpenSession feedback (allows reopening the
  // same session later; discarding on leaving the view is the safety net).
  const [pendingChatSession, setPendingChatSession] = useState<string | null>(null);
  const [pendingVaultPath, setPendingVaultPath] = useState<string | null>(null);
  // kb:// citation opened from a chat reply (KbLink event).
  const [pendingKbUri, setPendingKbUri] = useState<string | null>(null);
  useEffect(() => {
    const onOpenKb = (e: Event) => {
      setPendingKbUri(String((e as CustomEvent).detail));
      setView("kb");
    };
    window.addEventListener(OPEN_KB_EVENT, onOpenKb);
    return () => window.removeEventListener(OPEN_KB_EVENT, onOpenKb);
  }, []);
  const openSessionInChat = useCallback((sessionId: string) => {
    setPendingChatSession(sessionId);
    setView("chat");
  }, []);

  // The pending id is only valid until Chat mounts — on leaving the view, discard it so
  // future consumption (Chat.tsx, wave-2) does not reopen an old session.
  useEffect(() => {
    if (view !== "chat" && pendingChatSession) setPendingChatSession(null);
  }, [view, pendingChatSession]);
  useCommandPaletteShortcut(useCallback(() => setPaletteOpen(true), []));
  const toggleTheme = useCallback(() => {
    setThemeSetting(resolvedTheme() === "dark" ? "light" : "dark");
  }, []);

  // Return from the Microsoft 365 consent (gateway redirects to "/?m365=connected|m365_error=<code>").
  useEffect(() => {
    const url = new URL(window.location.href);
    const ok = url.searchParams.get("m365");
    const err = url.searchParams.get("m365_error");
    if (!ok && !err) return;
    url.searchParams.delete("m365");
    url.searchParams.delete("m365_error");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    if (ok === "connected") toast(t("settings.m365.justConnected"), "success");
    else if (err) toast(t(m365ErrorKey(err)), "error");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Vault permalink (#/vault/<path>): stashed until there is a session.
  useEffect(() => {
    if (!signedIn) return;
    const open = () => {
      stashVaultLink();
      const path = takeVaultLink();
      if (path) { setPendingVaultPath(path); setView("vault"); }
    };
    open();
    window.addEventListener("hashchange", open);
    return () => window.removeEventListener("hashchange", open);
  }, [signedIn]);

  useEffect(() => {
    stashVaultLink();
    const url = new URL(window.location.href);
    // Return from the "Sign in with Microsoft" login: one-time code → session.
    // (the JWT never travels in the URL; the code is erased from it before the exchange)
    const oidcCode = url.searchParams.get("oidc_code");
    if (oidcCode) {
      window.history.replaceState({}, "", url.pathname + url.hash);
      api<{ token: string }>("POST", "/auth/oidc/exchange", { code: oidcCode })
        .then((r) => {
          setToken(r.token);
          return api<Me>("GET", "/auth/me");
        })
        .then((profile) => {
          setMe(profile);
          setView("chat");
        })
        .catch(() => {
          setToken(null);
          setView("auth");
        });
      return;
    }
    const resetParam = url.searchParams.get("reset");
    if (resetParam) {
      setResetToken(resetParam);
      setView("auth");
      return;
    }
    const tokenParam = url.searchParams.get("token");
    if (tokenParam) {
      setAcceptToken(tokenParam);
      setView("auth");
      return;
    }
    if (!getToken()) {
      setView("auth");
      return;
    }
    api<Me>("GET", "/auth/me")
      .then((profile) => {
        setMe(profile);
        // Direct link to an app (#/apps/<folder>) opens straight on the Apps screen.
        setView(window.location.hash.startsWith("#/apps") ? "apps" : "chat");
      })
      .catch(() => {
        setToken(null);
        setView("auth");
      });
  }, []);

  const onResizeStart = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    dragRef.current = { startX: e.clientX, startW: (e.currentTarget.previousElementSibling as HTMLElement).offsetWidth };
    const onMove = (ev: MouseEvent) => {
      if (!dragRef.current) return;
      const w = Math.min(320, Math.max(200, dragRef.current.startW + ev.clientX - dragRef.current.startX));
      setSidebarW(w);
    };
    const onUp = () => {
      dragRef.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      setSidebarW((w) => {
        localStorage.setItem(SIDEBAR_KEY, String(w));
        return w;
      });
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  }, []);

  if (view === "loading") return <p style={{ margin: "20vh auto", textAlign: "center" }}>…</p>;
  if (view === "auth")
    return <AuthScreen acceptToken={acceptToken} resetToken={resetToken} onAuthed={(profile) => { setMe(profile); setView("chat"); }} />;

  const meSafe = me!;
  const quota = meSafe.quota;
  const showQuota = quota && !quota.unlimited;
  const usedPct = showQuota && quota.allowance_usd
    ? Math.min(100, Math.round(((quota.consumed_usd ?? 0) / quota.allowance_usd) * 100))
    : 0;
  const sidebarStyle = collapsed
    ? { width: "var(--sidebar-collapsed)" }
    : { width: `${sidebarW}px` };

  return (
    <NotificationsProvider openSession={openSessionInChat} news={collab.news} openNews={openCollab}>
    <div className={`layout ${collapsed ? "collapsed" : ""}`} style={{ gridTemplateColumns: `${sidebarStyle.width} 1fr` }}>
      <aside className={`sidebar ${collapsed ? "collapsed" : ""}`} style={{ width: sidebarStyle.width }}>
        <div className="brand">
          <button
            className="icon-btn"
            onClick={() => {
              setCollapsed((v) => {
                localStorage.setItem(COLLAPSED_KEY, v ? "0" : "1");
                return !v;
              });
            }}
            title={collapsed ? t("shell.sidebar.expand") : t("shell.sidebar.collapse")}
            aria-label={t("shell.sidebar.toggle")}
          >
            <Menu size={16} />
          </button>
          <span className="brand-word">nexus</span>
        </div>
        <nav>
          {NAV.filter((item) => (item.id !== "workflows" || workflowsAllowed) && (item.id !== "dashboards" || dashboardsAllowed) && (item.id !== "handover" || handoverCount > 0)).map((item) => (
            <button
              key={item.id}
              className={`nav-item ${view === item.id ? "active" : ""}`}
              onClick={() => setView(item.id)}
              title={collapsed ? t(NAV_KEYS[item.id as keyof typeof NAV_KEYS]) : undefined}
            >
              {item.icon}
              <span>{t(NAV_KEYS[item.id as keyof typeof NAV_KEYS])}</span>
              {item.id === "suggestions" && suggestionCount > 0 && <span className="nav-badge" aria-label={String(suggestionCount)}>{suggestionCount}</span>}
              {item.id === "collab" && collab.unread > 0 && <span className="nav-badge" aria-label={String(collab.unread)}>{collab.unread}</span>}
            </button>
          ))}
          {meSafe.role === "master" && (
            <>
              <button
                className={`nav-item ${view === "admin" ? "active" : ""}`}
                onClick={() => setView("admin")}
                title={collapsed ? t("shell.nav.admin") : undefined}
              >
                <ShieldCheck size={16} />
                <span>{t("shell.nav.admin")}</span>
              </button>
              <UpdateNotice
                info={versionInfo}
                state={updateState}
                collapsed={collapsed}
                onStart={startUpdate}
                onNotes={() => setNotesOpen(true)}
              />
            </>
          )}
        </nav>
        <UserMenu
          me={meSafe}
          collapsed={collapsed}
          quotaPct={showQuota ? usedPct : null}
          onSettings={() => setSettingsOpen(true)}
          version={meSafe.role === "master" && versionInfo?.current
            ? versionLabel(versionInfo.current, versionInfo.current_commit)
            : null}
          onVersion={() => setNotesOpen(true)}
          onLogout={() => { setToken(null); setMe(null); setView("auth"); }}
        />
        {!collapsed && (
          <div
            className="sidebar-resize"
            onMouseDown={onResizeStart}
            onDoubleClick={() => setSidebarW(240)}
            role="separator"
            aria-orientation="vertical"
            aria-label={t("shell.sidebar.resize")}
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") setSidebarW((w) => Math.max(200, w - 16));
              if (e.key === "ArrowRight") setSidebarW((w) => Math.min(320, w + 16));
            }}
          />
        )}
      </aside>

      <header className="topbar">
        <span className="view-title">{view in NAV_KEYS ? t(NAV_KEYS[view as keyof typeof NAV_KEYS]) : ""}</span>
        <button className="palette-trigger" onClick={() => setPaletteOpen(true)} title={t("shell.topbar.paletteTitle")}>
          <Search size={14} />
          <span className="palette-hint">{t("shell.topbar.paletteHint")}</span>
          <kbd>⌘K</kbd>
        </button>
        <NotificationsHeader />
      </header>

      <SettingsDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} />
      {meSafe.role === "master" && (
        <ReleaseNotesDialog
          open={notesOpen}
          info={versionInfo}
          onClose={() => setNotesOpen(false)}
          onUpdate={updateState === "running" ? undefined : startUpdate}
        />
      )}

      <main className="main-area">
        <ApprovalBanner enabled={satelliteAllowed} />
        {view === "chat" && (
          <Chat
            openSessionId={pendingChatSession}
            onConsumedOpenSession={() => setPendingChatSession(null)}
            onOpenInVault={(path) => { setPendingVaultPath(path); setView("vault"); }}
          />
        )}
        {view === "sessions" && <Sessions onOpenInChat={openSessionInChat} />}
        {view === "vault" && (
          <Vault
            openPath={pendingVaultPath}
            onConsumedOpenPath={() => setPendingVaultPath(null)}
            onOpenInChat={openSessionInChat}
          />
        )}
        {view === "kb" && (
          <Knowledge openUri={pendingKbUri} onConsumedOpenUri={() => setPendingKbUri(null)} />
        )}
        {view === "kanban" && <Kanban />}
        {view === "workflows" && <Workflows />}
        {view === "dashboards" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>
            <Dashboards openId={pendingDashboard} onOpenConsumed={() => setPendingDashboard(null)} />
          </Suspense>
        )}
        {view === "handover" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>
            <Handover
              onOpenInVault={(path) => { setPendingVaultPath(path); setView("vault"); }}
              onGoToVault={() => setView("vault")}
              onGrantsChanged={setHandoverCount}
            />
          </Suspense>
        )}
        {view === "collab" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>
            <Collab
              onOpenInVault={(path) => { setPendingVaultPath(path); setView("vault"); }}
              onUnread={collab.setUnread}
              tick={collab.newest}
              me={meSafe.email}
            />
          </Suspense>
        )}
        {view === "calendar" && <Calendar />}
        {view === "apps" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>
            <Apps onOpenInVault={(path) => { setPendingVaultPath(path); setView("vault"); }} />
          </Suspense>
        )}
        {view === "mente" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>
            <Mente onOpenInVault={(path) => { setPendingVaultPath(path); setView("vault"); }} />
          </Suspense>
        )}
        {view === "suggestions" && (
          <Suspense fallback={<p className="ax-note ax-loading">{t("common.loading")}</p>}>
            <SuggestionsInbox />
          </Suspense>
        )}
        {view === "admin" && meSafe.role === "master" && <Admin />}
      </main>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        setView={setView}
        role={meSafe.role}
        theme={resolvedTheme()}
        toggleTheme={toggleTheme}
      />
    </div>
    </NotificationsProvider>
  );
}

function ThemeSwitcher() {
  const { t } = useT();
  const setting = useThemeSetting();
  const options: { id: ThemeSetting; icon: React.ReactNode; label: string }[] = [
    { id: "light", icon: <Sun size={14} />, label: t("shell.theme.light") },
    { id: "dark", icon: <Moon size={14} />, label: t("shell.theme.dark") },
    { id: "system", icon: <Monitor size={14} />, label: t("shell.theme.system") },
  ];
  return (
    <div className="theme-select" role="radiogroup" aria-label={t("shell.theme.label")}>
      {options.map((opt) => (
        <button
          key={opt.id}
          className={setting === opt.id ? "active" : ""}
          onClick={() => {
            setThemeSetting(opt.id);
          }}
          aria-label={t("shell.theme.named", { name: opt.label })}
          title={t("shell.theme.named", { name: opt.label })}
        >
          {opt.icon}
        </button>
      ))}
    </div>
  );
}

/** Master-only sidebar notice: "new version available" + update button → POST
 * /admin/update. Status text covers running/done/failed; the final state is
 * decided by the caller (version comparison). Hidden when collapsed and not idle. */
function UpdateNotice({
  info,
  state,
  collapsed,
  onStart,
  onNotes,
}: {
  info: PlatformVersionInfo | null;
  state: "idle" | "running" | "done" | "failed";
  collapsed: boolean;
  onStart: () => void;
  onNotes: () => void;
}) {
  const { t } = useT();
  if (state === "idle" && !info?.update_available) return null;
  if (collapsed && state !== "idle") return null; // rail: no room for status text
  const status =
    state === "running" ? t("shell.update.running")
    : state === "done" ? t("shell.update.done")
    : state === "failed" ? t("shell.update.failed")
    : t("shell.update.available");
  return (
    <div title={collapsed ? status : undefined} style={{ display: "flex", flexDirection: "column", gap: 2, padding: "0 10px 6px" }}>
      {!collapsed && <span style={{ fontSize: 11, opacity: 0.75, paddingLeft: 4 }}>{status}</span>}
      {!collapsed && info?.update_available && (
        <span style={{ fontSize: 11, paddingLeft: 4 }}>
          {versionLabel(info.current, info.current_commit)} → {versionLabel(info.latest, info.latest_commit)}
        </span>
      )}
      {!collapsed && (
        <button className="nav-item" onClick={onNotes}>
          <FileText size={16} />
          <span>{t("shell.release.button")}</span>
        </button>
      )}
      {state === "idle" && (
        // collapsed rail has no room for the versions: open the dialog first
        <button className="nav-item" onClick={collapsed ? onNotes : onStart} title={collapsed ? status : undefined}>
          <RefreshCw size={16} />
          <span>{t("shell.update.button")}</span>
        </button>
      )}
    </div>
  );
}

/** Sidebar footer: avatar opens a menu with account, monthly spend, theme,
 * settings and sign out — takes non-navigation items off the topbar. */
function UserMenu({
  me,
  collapsed,
  quotaPct,
  onSettings,
  onLogout,
  version,
  onVersion,
}: {
  me: Me;
  collapsed: boolean;
  quotaPct: number | null;
  onSettings: () => void;
  onLogout: () => void;
  /** Running platform version (master only). */
  version: string | null;
  onVersion: () => void;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);
  const quota = me.quota;
  return (
    <div className="user-menu" ref={ref}>
      {open && (
        <div className="user-pop" role="menu">
          <div className="user-pop-head">
            <span className="email">{me.email}</span>
            <span className="muted">{me.role === "master" ? t("shell.user.master") : t("shell.user.regular")}</span>
          </div>
          {quotaPct !== null && quota && (
            <div className="user-pop-quota">
              <div className="row">
                <span>{t("shell.user.spent")}</span>
                <span className="num">
                  {t("shell.user.quotaOf", {
                    used: fmtCurrency(quota.consumed_usd ?? 0),
                    total: fmtCurrency(quota.allowance_usd ?? 0),
                  })}
                </span>
              </div>
              <div className="bar" aria-hidden><div style={{ width: `${quotaPct}%` }} /></div>
              {(quota.resets_left ?? 0) > 0 && (
                <button
                  className="link"
                  onClick={async () => {
                    try {
                      await api("POST", "/quota/reset");
                      window.location.reload();
                    } catch { /* 409 — sem resets */ }
                  }}
                >
                  {t("shell.user.renew", { n: quota.resets_left ?? 0 })}
                </button>
              )}
            </div>
          )}
          <div className="user-pop-row">
            <span>{t("shell.user.theme")}</span>
            <ThemeSwitcher />
          </div>
          <button className="user-pop-item" role="menuitem" aria-label={t("shell.user.settings")} onClick={() => { setOpen(false); onSettings(); }}>
            <Settings size={15} /> {t("shell.user.settings")}
          </button>
          {version && (
            <button className="user-pop-item" role="menuitem" onClick={() => { setOpen(false); onVersion(); }}>
              <FileText size={15} /> {t("shell.release.version", { version })}
            </button>
          )}
          <button className="user-pop-item" role="menuitem" onClick={onLogout}>
            <LogOut size={15} /> {t("shell.user.logout")}
          </button>
        </div>
      )}
      <button
        className="user-box"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        title={collapsed ? me.email : undefined}
      >
        <span className="avatar">{me.email[0].toUpperCase()}</span>
        <span className="user-meta">
          <span className="email">{me.email}</span>
          {quotaPct !== null && <span className="quota-line"><span style={{ width: `${quotaPct}%` }} /></span>}
        </span>
      </button>
    </div>
  );
}

function useNarrow(maxWidth: number): boolean {
  const query = `(max-width: ${maxWidth}px)`;
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const on = () => setNarrow(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [query]);
  return narrow;
}
