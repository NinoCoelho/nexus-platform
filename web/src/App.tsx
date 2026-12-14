import { useCallback, useEffect, useRef, useState } from "react";
import {
  Search,
  History,
  CalendarDays,
  Database,
  Columns3,
  MessageSquare,
  Monitor,
  Moon,
  ShieldCheck,
  Sun,
  FolderOpen,
  Menu,
  Settings,
} from "lucide-react";
import { api, getToken, setToken } from "./api";
import type { Me } from "./types";
import { applyTheme, setThemeSetting, useThemeEffect, type ThemeSetting } from "./styles/theme";
import { SettingsDialog } from "./components/SettingsDialog";
import { CommandPalette, useCommandPaletteShortcut } from "./components/CommandPalette";
import { resolvedTheme } from "./styles/theme";
import { AuthScreen } from "./screens/Auth";
import Chat from "./screens/Chat";
import Vault from "./screens/Vault";
import Kanban from "./screens/Kanban";
import Calendar from "./screens/Calendar";
import Apps from "./screens/Apps";
import Admin from "./screens/Admin";
import Sessions from "./screens/Sessions";

type View =
  | "loading"
  | "auth"
  | "chat"
  | "sessions"
  | "vault"
  | "calendar"
  | "kanban"
  | "apps"
  | "admin";

const NAV: { id: View; label: string; icon: React.ReactNode }[] = [
  { id: "chat", label: "Chat", icon: <MessageSquare size={16} /> },
  { id: "sessions", label: "Sessões", icon: <History size={16} /> },
  { id: "vault", label: "Vault", icon: <FolderOpen size={16} /> },
  { id: "calendar", label: "Calendário", icon: <CalendarDays size={16} /> },
  { id: "kanban", label: "Kanban", icon: <Columns3 size={16} /> },
  { id: "apps", label: "Apps", icon: <Database size={16} /> },
];

const VIEW_TITLES: Record<View, string> = {
  loading: "",
  auth: "",
  chat: "Chat",
  sessions: "Sessões",
  vault: "Vault",
  calendar: "Calendário",
  kanban: "Kanban",
  apps: "Apps",
  admin: "Admin",
};

const SIDEBAR_KEY = "nxp-sidebar-w";
const COLLAPSED_KEY = "nxp-sidebar-collapsed";

export default function App() {
  const [view, setView] = useState<View>("loading");
  const [me, setMe] = useState<Me | null>(null);
  const [acceptToken, setAcceptToken] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSED_KEY) === "1");
  const [sidebarW, setSidebarW] = useState(() => Number(localStorage.getItem(SIDEBAR_KEY)) || 240);
  const dragRef = useRef<{ startX: number; startW: number } | null>(null);

  useThemeEffect();

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Sessão escolhida na tela de Sessões para abrir no Chat — consumida via
  // openSessionId, com devolutiva onConsumedOpenSession (permite reabrir a
  // mesma sessão depois; o descarte ao sair da view é a rede de segurança).
  const [pendingChatSession, setPendingChatSession] = useState<string | null>(null);
  const openSessionInChat = useCallback((sessionId: string) => {
    setPendingChatSession(sessionId);
    setView("chat");
  }, []);

  // O id pendente vale só até o Chat montar — ao sair da view, descarta para
  // o consumo futuro (Chat.tsx, wave-2) não reabrir uma sessão antiga.
  useEffect(() => {
    if (view !== "chat" && pendingChatSession) setPendingChatSession(null);
  }, [view, pendingChatSession]);
  useCommandPaletteShortcut(useCallback(() => setPaletteOpen(true), []));
  const toggleTheme = useCallback(() => {
    setThemeSetting(resolvedTheme() === "dark" ? "light" : "dark");
  }, []);

  useEffect(() => {
    const url = new URL(window.location.href);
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
        setView("chat");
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
    return <AuthScreen acceptToken={acceptToken} onAuthed={(profile) => { setMe(profile); setView("chat"); }} />;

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
            title={collapsed ? "expandir painel" : "ocultar painel"}
            aria-label="alternar painel"
          >
            <Menu size={16} />
          </button>
          <span className="brand-mark">N</span>
          <span>Nexus Platform</span>
        </div>
        <nav>
          {NAV.map((item) => (
            <button
              key={item.id}
              className={`nav-item ${view === item.id ? "active" : ""}`}
              onClick={() => setView(item.id)}
              title={collapsed ? item.label : undefined}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
          {meSafe.role === "master" && (
            <button
              className={`nav-item ${view === "admin" ? "active" : ""}`}
              onClick={() => setView("admin")}
              title={collapsed ? "Admin" : undefined}
            >
              <ShieldCheck size={16} />
              <span>Admin</span>
            </button>
          )}
        </nav>
        {showQuota && (
          <div className="quota-box">
            <span className="num">
              ${(quota.consumed_usd ?? 0).toFixed(2)} / ${(quota.allowance_usd ?? 0).toFixed(2)} · mês
            </span>
            <div className="bar"><div style={{ width: `${usedPct}%` }} /></div>
            <button className="btn compact" onClick={async () => {
              try {
                await api("POST", "/quota/reset");
                window.location.reload();
              } catch { /* 409 — sem resets */ }
            }}>
              Resetar quota ({quota.resets_left})
            </button>
          </div>
        )}
        <div className="user-box">
          <span className="avatar">{meSafe.email[0].toUpperCase()}</span>
          <span className="user-meta">
            <span className="email">{meSafe.email}</span>
            <br />
            <button className="link" onClick={() => { setToken(null); setMe(null); setView("auth"); }}>
              Sair
            </button>
          </span>
        </div>
        {!collapsed && (
          <div
            className="sidebar-resize"
            onMouseDown={onResizeStart}
            onDoubleClick={() => setSidebarW(240)}
            role="separator"
            aria-orientation="vertical"
            aria-label="redimensionar sidebar"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") setSidebarW((w) => Math.max(200, w - 16));
              if (e.key === "ArrowRight") setSidebarW((w) => Math.min(320, w + 16));
            }}
          />
        )}
      </aside>

      <header className="topbar">
        <span className="view-title">{VIEW_TITLES[view]}</span>
        <button className="palette-trigger" onClick={() => setPaletteOpen(true)} title="Paleta de comandos">
          <Search size={13} /> <kbd>⌘K</kbd>
        </button>
        <button
          className="icon-btn"
          title="Configurações"
          aria-label="Configurações"
          onClick={() => setSettingsOpen(true)}
        >
          <Settings size={15} />
        </button>
        <ThemeSwitcher />
      </header>

      <SettingsDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} />

      <main className="main-area">
        {view === "chat" && (
          <Chat
            openSessionId={pendingChatSession}
            onConsumedOpenSession={() => setPendingChatSession(null)}
          />
        )}
        {view === "sessions" && <Sessions onOpenInChat={openSessionInChat} />}
        {view === "vault" && <Vault />}
        {view === "kanban" && <Kanban />}
        {view === "calendar" && <Calendar />}
        {view === "apps" && <Apps />}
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
  );
}

function ThemeSwitcher() {
  const [setting, setSettingState] = useState<ThemeSetting>("system");
  useEffect(() => {
    applyTheme();
  }, []);
  const options: { id: ThemeSetting; icon: React.ReactNode; label: string }[] = [
    { id: "light", icon: <Sun size={14} />, label: "claro" },
    { id: "dark", icon: <Moon size={14} />, label: "escuro" },
    { id: "system", icon: <Monitor size={14} />, label: "sistema" },
  ];
  return (
    <div className="theme-select" role="radiogroup" aria-label="tema">
      {options.map((opt) => (
        <button
          key={opt.id}
          className={setting === opt.id ? "active" : ""}
          onClick={() => {
            setSettingState(opt.id);
            setThemeSetting(opt.id);
          }}
          aria-label={`tema ${opt.label}`}
          title={`tema ${opt.label}`}
        >
          {opt.icon}
        </button>
      ))}
    </div>
  );
}
