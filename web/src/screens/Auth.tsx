import "../styles/auth.css";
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
  if (bootstrapOpen === null) return <Shell><p className="muted">…</p></Shell>;
  if (bootstrapOpen) return <Bootstrap onAuthed={done} />;
  return <Login onAuthed={done} />;
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="auth-wrap">
      <aside className="auth-cover">
        <span className="auth-wordmark">nexus</span>
        <div className="auth-pitch">
          <p className="auth-lede">Um agente que trabalha com você e lembra do que importa.</p>
          <p className="auth-sub">
            Conversas, notas e tarefas ficam num vault de arquivos seu — o agente lê e escreve ali, então a memória
            é legível, editável e continua com você de uma sessão para a outra.
          </p>
        </div>
      </aside>
      <main className="auth-card">
        <span className="auth-wordmark auth-wordmark-small" aria-hidden="true">nexus</span>
        {children}
      </main>
    </div>
  );
}

function Bootstrap({ onAuthed }: { onAuthed: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <Shell>
        <h1 className="auth-title">Configuração inicial</h1>
        <p className="muted auth-note">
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
    </Shell>
  );
}

const OIDC_ERRORS: Record<string, string> = {
  domain: "O domínio desta conta Microsoft não é permitido aqui.",
  not_provisioned: "Sua conta ainda não foi liberada. Peça um convite ao administrador.",
  not_linked: "Este e-mail já tem uma conta. Peça ao administrador para ligá-la ao login Microsoft.",
  master_link: "Contas de administração entram com a senha.",
  disabled: "Esta conta está desativada.",
  token_expired: "A sessão Microsoft expirou. Tente entrar de novo.",
  idp_denied: "O login Microsoft foi cancelado.",
  idp_unreachable: "Não foi possível falar com a Microsoft agora. Tente novamente em instantes.",
};

/** Lê (e limpa da URL) o erro devolvido pelo callback do login Microsoft. */
function takeOidcError(): string {
  const url = new URL(window.location.href);
  const code = url.searchParams.get("oidc_error");
  if (!code) return "";
  url.searchParams.delete("oidc_error");
  window.history.replaceState({}, "", url.pathname + url.search + url.hash);
  return OIDC_ERRORS[code] ?? "Não foi possível entrar com a Microsoft.";
}

function Login({ onAuthed }: { onAuthed: (token: string) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(takeOidcError);
  // O botão só existe quando o administrador liga o OIDC (augmenta a senha).
  const [sso, setSso] = useState<{ enabled: boolean; label: string } | null>(null);
  useEffect(() => {
    api<{ enabled: boolean; label: string }>("GET", "/auth/oidc/status")
      .then(setSso)
      .catch(() => setSso(null));
  }, []);
  return (
    <Shell>
        <h1 className="auth-title">Entrar</h1>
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
        {sso?.enabled && (
          <>
            <p className="muted auth-note" style={{ textAlign: "center", margin: "var(--space-4) 0 var(--space-2)" }}>ou</p>
            <Button
              variant="secondary"
              style={{ width: "100%" }}
              type="button"
              onClick={() => { window.location.href = "/auth/oidc/login"; }}
            >
              {sso.label || "Entrar com Microsoft"}
            </Button>
          </>
        )}
        {error && <p className="error">{error}</p>}
    </Shell>
  );
}

function Accept({ tokenParam, onAuthed }: { tokenParam: string; onAuthed: (token: string) => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <Shell>
        <h1 className="auth-title">Aceitar convite</h1>
        <p className="muted auth-note">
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
    </Shell>
  );
}
