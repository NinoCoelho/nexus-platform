import { useCallback, useEffect, useState } from "react";
import { api, setToken } from "../api";
import type { Me } from "../types";
import { Button } from "../components/Button";
import { Input } from "../components/Input";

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
  if (bootstrapOpen === null) return <div className="auth-wrap"><div className="auth-card"><p className="muted">…</p></div></div>;
  if (bootstrapOpen) return <Bootstrap onAuthed={done} />;
  return <Login onAuthed={done} />;
}

function Brand() {
  return (
    <div className="auth-brand">
      <span className="brand-mark">N</span>
      <span className="auth-wordmark">Nexus Platform</span>
    </div>
  );
}

function Bootstrap({ onAuthed }: { onAuthed: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <Brand />
        <p className="auth-title">Configuração inicial</p>
        <p className="muted" style={{ margin: "0 0 16px" }}>
          A primeira conta criada torna-se master (administração).
        </p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/bootstrap", { email, password });
              onAuthed(r.token);
            } catch (err) {
              setError(String(err));
            }
          }}
        >
          <Input label="Email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
          <Input label="Senha" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            Criar conta master
          </Button>
        </form>
        {error && <p className="error">{error}</p>}
      </div>
    </div>
  );
}

function Login({ onAuthed }: { onAuthed: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <Brand />
        <p className="auth-title">Entrar</p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/login", { email, password });
              onAuthed(r.token);
            } catch (err) {
              setError("Email ou senha incorretos.");
            }
          }}
        >
          <Input label="Email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
          <Input label="Senha" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            Entrar
          </Button>
        </form>
        {error && <p className="error">{error}</p>}
      </div>
    </div>
  );
}

function Accept({ tokenParam, onAuthed }: { tokenParam: string; onAuthed: (token: string) => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <Brand />
        <p className="auth-title">Aceitar convite</p>
        <p className="muted" style={{ margin: "0 0 16px" }}>
          Defina sua senha para <code>{tokenParam.slice(0, 10)}…</code>
        </p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/accept", { token: tokenParam, password });
              onAuthed(r.token);
            } catch (err) {
              setError(String(err));
            }
          }}
        >
          <Input label="Senha" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            Criar conta
          </Button>
        </form>
        {error && <p className="error">{error}</p>}
      </div>
    </div>
  );
}
