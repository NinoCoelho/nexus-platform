import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, getToken, setToken, sseStream } from "./api";

type Me = {
  id: string;
  email: string;
  role: string;
  plan: string | null;
  quota: {
    unlimited?: boolean;
    consumed_usd?: number;
    allowance_usd?: number;
    week_gate_usd?: number;
    week_spent_usd?: number;
    resets_left?: number;
  };
};

type SessionInfo = { id: string; title?: string; updated_at?: string };
type Msg = { role: "user" | "assistant"; content: string };

export default function App() {
  const [view, setView] = useState<"loading" | "auth" | "main">("loading");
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
        setView("main");
      })
      .catch(() => {
        setToken(null);
        setView("auth");
      });
  }, []);

  if (view === "loading") return <p style={{ margin: "20vh auto", textAlign: "center" }}>…</p>;
  if (view === "auth")
    return <AuthScreen acceptToken={acceptToken} onAuthed={(profile) => { setMe(profile); setView("main"); }} />;
  return <Main me={me!} onLogout={() => { setToken(null); setMe(null); setView("auth"); }} />;
}

function AuthScreen({
  acceptToken,
  onAuthed,
}: {
  acceptToken: string | null;
  onAuthed: (me: Me) => void;
}) {
  const [bootstrapOpen, setBootstrapOpen] = useState<boolean | null>(null);
  useEffect(() => {
    api<{ bootstrap_open: boolean }>("GET", "/auth/status")
      .then((s) => setBootstrapOpen(s.bootstrap_open))
      .catch(() => setBootstrapOpen(false));
  }, []);
  const done = useCallback(
    (token: string) => {
      setToken(token);
      api<Me>("GET", "/auth/me").then(onAuthed);
    },
    [onAuthed],
  );
  if (acceptToken) return <Accept tokenParam={acceptToken} onAuthed={done} />;
  if (bootstrapOpen === null) return <div className="card"><p>…</p></div>;
  if (bootstrapOpen) return <Bootstrap onAuthed={done} />;
  return <Login onAuthed={done} />;
}

function Bootstrap({ onAuthed }: { onAuthed: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <div className="card">
      <h1>Nexus Platform — bootstrap</h1>
      <p className="muted">Primeira conta = master.</p>
      <input placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <input placeholder="senha" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
      <button onClick={async () => {
        try {
          const r = await api<{ token: string }>("POST", "/auth/bootstrap", { email, password });
          onAuthed(r.token);
        } catch (e) { setError(String(e)); }
      }}>Criar conta master</button>
      {error && <p className="error">{error}</p>}
    </div>
  );
}

function Login({ onAuthed }: { onAuthed: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <div className="card">
      <h1>Nexus Platform</h1>
      <input placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <input placeholder="senha" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
      <button onClick={async () => {
        try {
          const r = await api<{ token: string }>("POST", "/auth/login", { email, password });
          onAuthed(r.token);
        } catch (e) { setError(String(e)); }
      }}>Entrar</button>
      {error && <p className="error">{error}</p>}
    </div>
  );
}

function Accept({ tokenParam, onAuthed }: { tokenParam: string; onAuthed: (token: string) => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <div className="card">
      <h1>Aceitar convite</h1>
      <p className="muted">Defina sua senha para <code>{tokenParam.slice(0, 10)}…</code></p>
      <input placeholder="senha" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
      <button onClick={async () => {
        try {
          const r = await api<{ token: string }>("POST", "/auth/accept", { token: tokenParam, password });
          onAuthed(r.token);
        } catch (e) { setError(String(e)); }
      }}>Criar conta</button>
      {error && <p className="error">{error}</p>}
    </div>
  );
}

function Main({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const [admin, setAdmin] = useState(false);
  const quota = me.quota;
  const showQuota = quota && !quota.unlimited;
  return (
    <div className="layout">
      <aside className="sidebar">
        <strong>Nexus Platform</strong>
        <p className="muted">{me.email} · {me.role}{me.plan ? ` · ${me.plan}` : ""}</p>
        <button onClick={onLogout}>Sair</button>
        {me.role === "master" && (
          <button onClick={() => setAdmin((v) => !v)}>{admin ? "← Chat" : "Admin"}</button>
        )}
        {showQuota && (
          <p className="muted">
            mês: ${quota.consumed_usd?.toFixed(2)} / ${quota.allowance_usd?.toFixed(2)}
            {" · semana: "}${quota.week_spent_usd?.toFixed(2)} / ${quota.week_gate_usd?.toFixed(2)}
            {" · resets: "}{quota.resets_left}
            <button style={{ marginTop: "0.4rem", width: "100%" }} onClick={async () => {
              try {
                await api("POST", "/quota/reset");
                window.location.reload();
              } catch { /* 409 — sem resets */ }
            }}>Resetar quota</button>
          </p>
        )}
      </aside>
      {admin && me.role === "master" ? <Admin /> : <Chat />}
    </div>
  );
}

function Chat() {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [quotaHit, setQuotaHit] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  const refreshSessions = useCallback(async () => {
    const list = await api<SessionInfo[]>("GET", "/api/sessions?limit=50");
    setSessions(Array.isArray(list) ? list : []);
  }, []);
  useEffect(() => { void refreshSessions(); }, [refreshSessions]);

  useEffect(() => {
    if (!current) { setMessages([]); return; }
    api<{ messages?: { role: string; content: string }[] }>("GET", `/api/sessions/${current}`)
      .then((detail) => {
        const history = (detail.messages ?? [])
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({ role: m.role as Msg["role"], content: m.content }));
        setMessages(history);
      })
      .catch(() => setMessages([]));
  }, [current]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages]);

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setBusy(true);
    setQuotaHit(null);
    setMessages((prev) => [...prev, { role: "user", content: text }, { role: "assistant", content: "" }]);
    try {
      const payload: Record<string, unknown> = { message: text, surface: "web" };
      if (current) payload.session_id = current;
      let gotContent = false;
      for await (const frame of sseStream("POST", "/api/chat/stream", payload)) {
        const obj = JSON.parse(frame.data) as Record<string, unknown>;
        const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined);
        if (kind === "session" && typeof obj.session_id === "string") setCurrent(obj.session_id);
        // reasoning do modelo (GLM/DeepSeek) chega como evento separado —
        // NÃO vai pro texto da resposta
        if (kind === "thinking") continue;
        if (kind === "delta" && typeof obj.text === "string" && obj.text) {
          gotContent = true;
          setMessages((prev) => {
            const last = prev[prev.length - 1];
            return [...prev.slice(0, -1), { role: "assistant", content: last.content + obj.text }];
          });
        }
        const text0 = JSON.stringify(obj);
        if (text0.includes("quota_exceeded")) {
          setQuotaHit("Quota excedida — aguarde a próxima semana ou use um reset.");
        }
        if (kind === "done") {
          // se nenhum delta chegou, usa o reply completo do done
          const reply = obj.reply as string | undefined;
          if (!gotContent && reply) {
            setMessages((prev) => [...prev.slice(0, -1), { role: "assistant", content: reply }]);
          }
          if (typeof obj.session_id === "string") setCurrent(obj.session_id);
          break;
        }
        if (kind === "turn_settled") break;
      }
    } catch (e) {
      setQuotaHit(String(e));
    } finally {
      setBusy(false);
      void refreshSessions();
    }
  }

  return (
    <div className="main">
      {quotaHit && <div className="banner">{quotaHit}</div>}
      <div className="messages" ref={scroller}>
        {messages.length === 0 && <p className="muted">Converse com seu agente.</p>}
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>{m.content || "…"}</div>
        ))}
      </div>
      <div className="composer">
        <input
          placeholder={busy ? "…" : "Mensagem"}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void send(); }}
        />
        <button onClick={() => void send()} disabled={busy}>{busy ? "…" : "Enviar"}</button>
      </div>
      <aside className="sidebar" style={{ position: "absolute", right: 0, top: 0, bottom: 0, borderLeft: "1px solid #262c3a", borderRight: "none", width: 220 }}>
        <strong style={{ fontSize: "0.85rem" }}>Sessões</strong>
        <button className="new" onClick={() => { setCurrent(null); setMessages([]); }}>+ Nova conversa</button>
        {sessions.map((s) => (
          <button
            key={s.id}
            className={`session ${s.id === current ? "active" : ""}`}
            onClick={() => setCurrent(s.id)}
            title={s.title || s.id}
          >
            {s.title || s.id.slice(0, 12)}
          </button>
        ))}
        {sessions.length === 0 && <p className="muted">nenhuma sessão</p>}
      </aside>
    </div>
  );
}

type Invite = { token: string; email: string; link: string; expires_at: string; used_at: string | null };
type Plan = { id: string; name: string; quota_monthly_usd: number | null; gate_weekly_pct: number; resets_per_month: number };
type UserRow = { id: string; email: string; role: string; plan_id: string | null };
type SessionRow = { id: string; user_id: string; revoked_at: string | null };
type UsageRow = { user_id: string; calls: number; cost_usd: number };
type WorkerRow = { user_id: string; pid: number; alive: boolean; idle_secs: number };

function Admin() {
  const [invites, setInvites] = useState<Invite[]>([]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [usage, setUsage] = useState<UsageRow[]>([]);
  const [workers, setWorkers] = useState<WorkerRow[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [lastLink, setLastLink] = useState("");
  const [planName, setPlanName] = useState("");
  const [planQuota, setPlanQuota] = useState("10");

  const refresh = useMemo(() => async () => {
    setInvites(await api<Invite[]>("GET", "/admin/invites"));
    setPlans(await api<Plan[]>("GET", "/admin/plans"));
    setUsers(await api<UserRow[]>("GET", "/admin/users"));
    setSessions(await api<SessionRow[]>("GET", "/admin/sessions"));
    setUsage((await api<{ rows: UsageRow[] }>("GET", "/admin/usage")).rows);
    setWorkers(await api<WorkerRow[]>("GET", "/admin/workers"));
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <div className="admin">
      <section>
        <h2>Convites</h2>
        <div className="row">
          <input placeholder="email do convidado" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} />
          <button onClick={async () => {
            const inv = await api<Invite>("POST", "/admin/invites", { email: inviteEmail });
            setLastLink(inv.link);
            void refresh();
          }}>Criar convite</button>
        </div>
        {lastLink && <p>Link: <code>{lastLink}</code></p>}
        <table>
          <tbody>
            {invites.map((inv) => (
              <tr key={inv.token}>
                <td>{inv.email}</td>
                <td>{inv.used_at ? "usado" : "pendente"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Planos</h2>
        <div className="row">
          <input placeholder="nome" value={planName} onChange={(e) => setPlanName(e.target.value)} />
          <input placeholder="quota mensal US$ (vazio = ilimitado)" value={planQuota} onChange={(e) => setPlanQuota(e.target.value)} />
          <button onClick={async () => {
            const quota = parseFloat(planQuota);
            await api("POST", "/admin/plans", {
              name: planName,
              quota_monthly_usd: Number.isFinite(quota) ? quota : null,
            });
            void refresh();
          }}>Criar plano</button>
        </div>
        <table>
          <tbody>
            {plans.map((p) => (
              <tr key={p.id}>
                <td>{p.name}</td>
                <td>{p.quota_monthly_usd == null ? "ilimitado" : `$${p.quota_monthly_usd}/mês`}</td>
                <td>gate {p.gate_weekly_pct}%</td>
                <td>{p.resets_per_month} resets</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Usuários</h2>
        <table>
          <tbody>
            {users.map((u) => <tr key={u.id}><td>{u.email}</td><td>{u.role}</td></tr>)}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Sessões (revogar em 1 clique)</h2>
        <table>
          <tbody>
            {sessions.map((s) => (
              <tr key={s.id}>
                <td>{s.user_id.slice(0, 8)}…</td>
                <td>{s.revoked_at ? "revogada" : "ativa"}</td>
                <td>
                  {!s.revoked_at && (
                    <button onClick={async () => {
                      await api("DELETE", `/admin/sessions/${s.id}`);
                      void refresh();
                    }}>Revogar</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Uso</h2>
        <table>
          <tbody>
            {usage.map((row) => (
              <tr key={row.user_id}>
                <td>{row.user_id.slice(0, 8)}…</td>
                <td>{row.calls} chamadas</td>
                <td>${Number(row.cost_usd).toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2>Workers</h2>
        <table>
          <tbody>
            {workers.map((w) => (
              <tr key={w.user_id}>
                <td>{w.user_id.slice(0, 8)}…</td>
                <td>{w.alive ? `vivo (idle ${w.idle_secs}s)` : "morto"}</td>
              </tr>
            ))}
            {workers.length === 0 && <tr><td className="muted">nenhum worker ativo</td></tr>}
          </tbody>
        </table>
      </section>
    </div>
  );
}
