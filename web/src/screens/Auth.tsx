// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import "../styles/auth.css";
import { useCallback, useEffect, useState } from "react";
import { api, setToken } from "../api";
import type { Me } from "../types";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { errorMessage, t, useT } from "../i18n";
import type { I18nKey } from "../i18n";

export function AuthScreen({
  acceptToken,
  resetToken = null,
  onAuthed,
}: {
  acceptToken: string | null;
  resetToken?: string | null;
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
  if (resetToken) return <Reset tokenParam={resetToken} onAuthed={done} />;
  if (acceptToken) return <Accept tokenParam={acceptToken} onAuthed={done} />;
  if (bootstrapOpen === null) return <Shell><p className="muted">…</p></Shell>;
  if (bootstrapOpen) return <Bootstrap onAuthed={done} />;
  return <Login onAuthed={done} />;
}

function Shell({ children }: { children: React.ReactNode }) {
  const { t } = useT();
  return (
    <div className="auth-wrap">
      <aside className="auth-cover">
        <span className="auth-wordmark">nexus</span>
        <div className="auth-pitch">
          <p className="auth-lede">{t("auth.pitch.lede")}</p>
          <p className="auth-sub">
            {t("auth.pitch.sub")}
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
  const { t } = useT();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <Shell>
        <h1 className="auth-title">{t("auth.bootstrap.title")}</h1>
        <p className="muted auth-note">
          {t("auth.bootstrap.note")}
        </p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/bootstrap", { email, password });
              onAuthed(r.token);
            } catch (err) {
              setError(errorMessage(err));
            }
          }}
        >
          <Input label={t("auth.field.email")} type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
          <Input label={t("auth.field.password")} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            {t("auth.bootstrap.submit")}
          </Button>
        </form>
        {error && <p className="error">{error}</p>}
    </Shell>
  );
}

const OIDC_ERRORS: Record<string, I18nKey> = {
  domain: "auth.oidc.domain",
  not_provisioned: "auth.oidc.not_provisioned",
  not_linked: "auth.oidc.not_linked",
  master_link: "auth.oidc.master_link",
  disabled: "auth.oidc.disabled",
  token_expired: "auth.oidc.token_expired",
  idp_denied: "auth.oidc.idp_denied",
  idp_unreachable: "auth.oidc.idp_unreachable",
};

/** Reads (and clears from the URL) the error returned by the Microsoft login callback. */
function takeOidcError(): string {
  const url = new URL(window.location.href);
  const code = url.searchParams.get("oidc_error");
  if (!code) return "";
  url.searchParams.delete("oidc_error");
  window.history.replaceState({}, "", url.pathname + url.search + url.hash);
  return t(OIDC_ERRORS[code] ?? "auth.oidc.unknown");
}

function Login({ onAuthed }: { onAuthed: (token: string) => void }) {
  const { t } = useT();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(takeOidcError);
  // The button only exists when the administrator enables OIDC (augments the password).
  const [sso, setSso] = useState<{ enabled: boolean; label: string } | null>(null);
  useEffect(() => {
    api<{ enabled: boolean; label: string }>("GET", "/auth/oidc/status")
      .then(setSso)
      .catch(() => setSso(null));
  }, []);
  return (
    <Shell>
        <h1 className="auth-title">{t("auth.login.title")}</h1>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/login", { email, password });
              onAuthed(r.token);
            } catch (err) {
              setError(t("auth.login.invalid"));
            }
          }}
        >
          <Input label={t("auth.field.email")} type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
          <Input label={t("auth.field.password")} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            {t("auth.login.submit")}
          </Button>
        </form>
        {sso?.enabled && (
          <>
            <p className="muted auth-note" style={{ textAlign: "center", margin: "var(--space-4) 0 var(--space-2)" }}>{t("auth.login.or")}</p>
            <Button
              variant="secondary"
              style={{ width: "100%" }}
              type="button"
              onClick={() => { window.location.href = "/auth/oidc/login"; }}
            >
              {sso.label || t("auth.login.microsoft")}
            </Button>
          </>
        )}
        <p className="muted auth-note" style={{ textAlign: "center", marginTop: "var(--space-4)" }}>{t("auth.login.forgot")}</p>
        {error && <p className="error">{error}</p>}
    </Shell>
  );
}

function Reset({ tokenParam, onAuthed }: { tokenParam: string; onAuthed: (token: string) => void }) {
  const { t } = useT();
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <Shell>
        <h1 className="auth-title">{t("auth.reset.title")}</h1>
        <p className="muted auth-note">{t("auth.reset.note")}</p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/reset", { token: tokenParam, password });
              window.history.replaceState({}, "", window.location.pathname);
              onAuthed(r.token);
            } catch (err) {
              setError(errorMessage(err));
            }
          }}
        >
          <Input label={t("auth.field.password")} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" minLength={8} />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            {t("auth.reset.submit")}
          </Button>
        </form>
        {error && <p className="error">{error}</p>}
    </Shell>
  );
}

function Accept({ tokenParam, onAuthed }: { tokenParam: string; onAuthed: (token: string) => void }) {
  const { t } = useT();
  const [setPre, setPost] = t("auth.accept.setPassword", { token: "\u0000" }).split("\u0000");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  return (
    <Shell>
        <h1 className="auth-title">{t("auth.accept.title")}</h1>
        <p className="muted auth-note">
          {setPre}<code>{tokenParam.slice(0, 10)}…</code>{setPost}
        </p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const r = await api<{ token: string }>("POST", "/auth/accept", { token: tokenParam, password });
              // The invite token is single-use: drop it from the URL so a refresh doesn't land on it again.
              window.history.replaceState({}, "", window.location.pathname);
              onAuthed(r.token);
            } catch (err) {
              setError(errorMessage(err));
            }
          }}
        >
          <Input label={t("auth.field.password")} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          <Button variant="primary" style={{ width: "100%" }} type="submit">
            {t("auth.accept.submit")}
          </Button>
        </form>
        {error && <p className="error">{error}</p>}
    </Shell>
  );
}
