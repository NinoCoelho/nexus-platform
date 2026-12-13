import { useEffect, useState } from "react";
import { api, getToken, setToken } from "./api";
import type { Me } from "./types";
import { AuthScreen } from "./screens/Auth";
import Chat from "./screens/Chat";
import Vault from "./screens/Vault";
import Admin from "./screens/Admin";

type View = "loading" | "auth" | "chat" | "vault" | "calendar" | "kanban" | "apps" | "admin";

const NAV: { id: View; label: string }[] = [
  { id: "chat", label: "Chat" },
  { id: "vault", label: "Vault" },
  { id: "calendar", label: "Calendário" },
  { id: "kanban", label: "Kanban" },
  { id: "apps", label: "Apps" },
];

export default function App() {
  const [view, setView] = useState<View>("loading");
  const [me, setMe] = useState<Me | null>(null);
  const [acceptToken, setAcceptToken] = useState<string | null>(null);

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

  if (view === "loading") return <p style={{ margin: "20vh auto", textAlign: "center" }}>…</p>;
  if (view === "auth")
    return <AuthScreen acceptToken={acceptToken} onAuthed={(profile) => { setMe(profile); setView("chat"); }} />;

  const meSafe = me!;
  const quota = meSafe.quota;
  const showQuota = quota && !quota.unlimited;

  return (
    <div className="layout">
      <aside className="sidebar">
        <strong>Nexus Platform</strong>
        <p className="muted">{meSafe.email}{meSafe.plan ? ` · ${meSafe.plan}` : ""}</p>
        <nav className="main-nav">
          {NAV.map((item) => (
            <button
              key={item.id}
              className={`nav-item ${view === item.id ? "active" : ""}`}
              onClick={() => setView(item.id)}
            >
              {item.label}
            </button>
          ))}
          {meSafe.role === "master" && (
            <button className={`nav-item ${view === "admin" ? "active" : ""}`} onClick={() => setView("admin")}>
              Admin
            </button>
          )}
        </nav>
        {showQuota && (
          <div className="quota-box">
            <p className="muted">
              mês ${quota.consumed_usd?.toFixed(2)} / ${quota.allowance_usd?.toFixed(2)}
              {" · semana "}${quota.week_spent_usd?.toFixed(2)} / ${quota.week_gate_usd?.toFixed(2)}
              {" · resets "}{quota.resets_left}
            </p>
            <button style={{ width: "100%" }} onClick={async () => {
              try {
                await api("POST", "/quota/reset");
                window.location.reload();
              } catch { /* 409 — sem resets */ }
            }}>Resetar quota</button>
          </div>
        )}
        <button className="logout" onClick={() => { setToken(null); setMe(null); setView("auth"); }}>Sair</button>
      </aside>
      <main className="main-area">
        {view === "chat" && <Chat />}
        {view === "vault" && <Vault />}
        {view === "admin" && meSafe.role === "master" && <Admin />}
        {(view === "calendar" || view === "kanban" || view === "apps") && (
          <Placeholder name={NAV.find((n) => n.id === view)?.label ?? view} />
        )}
      </main>
    </div>
  );
}

function Placeholder({ name }: { name: string }) {
  return (
    <div className="placeholder">
      <h2>{name}</h2>
      <p className="muted">
        Visão em construção — próxima iteração do bloco A (§5.5 do plano).
      </p>
    </div>
  );
}
