import { useCallback, useEffect, useState } from "react";
import { api, setToken } from "../api";
import type { Me } from "../types";

export function AuthScreen({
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
