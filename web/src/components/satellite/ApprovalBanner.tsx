// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Modo ausente: aprovar/negar pedidos de controle do computador de qualquer tela + Stop remoto.
// Mounted globally in the shell. Only polls with can_satellite and a connected satellite, and pauses when the tab is hidden.

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api } from "../../api";
import { errorMessage, fmtTime, useT } from "../../i18n";
import { Button } from "../Button";
import { Input } from "../Input";
import { toast } from "../ui";
import {
  decideApproval, fetchApprovals, haltDesktop,
  type Approval, type ApprovalsState,
} from "./approvalsApi";

const POLL_MS = 3000;
const GATE_MS = 15000;

function errorCode(e: unknown): string {
  if (!(e instanceof ApiError)) return "";
  const b = (e.body ?? {}) as Record<string, unknown>;
  const d = (b.detail && typeof b.detail === "object" ? b.detail : {}) as Record<string, unknown>;
  return String(b.code ?? d.code ?? "");
}

export function ApprovalBanner({ enabled }: { enabled: boolean }) {
  const { t } = useT();
  const [connected, setConnected] = useState(false);
  const [state, setState] = useState<ApprovalsState | null>(null);
  const [showRecent, setShowRecent] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [halting, setHalting] = useState<string | null>(null);
  const stopped = useRef(false);

  // Gate: there is only something to approve if the satellite is connected (onboarding also says whether the account is eligible).
  useEffect(() => {
    if (!enabled) { setConnected(false); setState(null); return; }
    stopped.current = false;
    let alive = true;
    async function gate() {
      if (document.hidden) return;
      try {
        const d = await api<{ eligible: boolean; connected: boolean }>("GET", "/api/satellite/onboarding");
        if (alive) setConnected(d.eligible && d.connected);
      } catch (e) {
        if (alive) setConnected(false);
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) stopped.current = true;
      }
    }
    void gate();
    const id = setInterval(() => { if (!stopped.current) void gate(); }, GATE_MS);
    return () => { alive = false; clearInterval(id); };
  }, [enabled]);

  const refresh = useCallback(async () => {
    if (document.hidden || stopped.current) return;
    try {
      setState(await fetchApprovals());
    } catch (e) {
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) { stopped.current = true; setState(null); }
    }
  }, []);

  useEffect(() => {
    if (!enabled || !connected) { setState(null); return; }
    void refresh();
    const id = setInterval(() => void refresh(), POLL_MS);
    const onVis = () => { if (!document.hidden) void refresh(); };
    document.addEventListener("visibilitychange", onVis);
    return () => { clearInterval(id); document.removeEventListener("visibilitychange", onVis); };
  }, [enabled, connected, refresh]);

  const pending = state?.pending ?? [];
  const away = state?.away ?? [];
  useEffect(() => {
    if (!pending.length) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [pending.length]);

  async function halt(deviceId: string, name: string) {
    setHalting(deviceId);
    try {
      await haltDesktop(deviceId);
      toast(t("shell.approvals.halted", { device: name }), "success");
    } catch (e) {
      toast(errorCode(e) === "device_offline" ? t("shell.approvals.errOffline") : errorMessage(e), "error");
    } finally {
      setHalting(null);
      void refresh();
    }
  }

  const recent = (state?.recent ?? []).slice(0, 20);
  if (!pending.length && !away.length) return null;

  return (
    <section className="appr" aria-label={t("shell.approvals.title")}>
      <div role="alert" aria-live="assertive">
        {pending.map((a) => <PendingCard key={a.id} a={a} now={now} onDone={refresh} />)}
      </div>
      {away.map((d) => {
        const apps = d.apps.length ? d.apps.join(", ") : t("shell.approvals.anyApp");
        return (
          <div className="appr-away" key={d.device_id}>
            <span>
              {d.until
                ? t("shell.approvals.awayBar", { device: d.name, apps, until: fmtTime(d.until) })
                : t("shell.approvals.awayBarNoUntil", { device: d.name, apps })}
            </span>
            <Button variant="destructive" size="compact" loading={halting === d.device_id}
              onClick={() => void halt(d.device_id, d.name)}>
              {t("shell.approvals.halt")}
            </Button>
          </div>
        );
      })}
      <button className="appr-toggle" aria-expanded={showRecent} onClick={() => setShowRecent((v) => !v)}>
        {t("shell.approvals.recent")} ({recent.length})
      </button>
      {showRecent && (
        <ul className="appr-recent">
          {recent.length === 0 && <li>{t("shell.approvals.recentEmpty")}</li>}
          {recent.map((r) => (
            <li key={r.id}>
              <strong>{t(`shell.approvals.status.${r.status}`)}</strong> · {r.summary}
              {r.decided_by ? ` · ${t("shell.approvals.by", { who: r.decided_by })}` : ""}
              {r.decided_at ? ` · ${fmtTime(r.decided_at, { dateStyle: "short", timeStyle: "short" })}` : ""}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function PendingCard({ a, now, onDone }: { a: Approval; now: number; onDone: () => Promise<void> }) {
  const { t } = useT();
  const [asking, setAsking] = useState(false);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const left = Math.max(0, Math.ceil((Date.parse(a.expires_at) - now) / 1000));

  async function decide(decision: "approve" | "deny") {
    const pw = decision === "approve" ? password : "";
    setPassword(""); // a senha nunca fica em estado depois do envio
    setBusy(true);
    setError("");
    try {
      await decideApproval(a.id, decision, pw);
      setAsking(false);
      await onDone();
    } catch (e) {
      const code = errorCode(e);
      setError(
        (code === "reauth_required" || code === "invalid_credentials") ? t("shell.approvals.errWrongPassword")
        : code === "approval_expired" ? t("shell.approvals.errExpired")
        : code === "already_decided" ? t("shell.approvals.errDecided")
        : code === "device_offline" ? t("shell.approvals.errOffline")
        : errorMessage(e),
      );
      if (code && code !== "reauth_required" && code !== "invalid_credentials") { setAsking(false); void onDone(); }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={`appr-card ${a.destructive ? "destructive" : ""}`}>
      <div className="appr-head">
        <strong>{t("shell.approvals.pending")}</strong>
        {a.destructive && <span className="appr-badge">{t("shell.approvals.destructive")}</span>}
        <span className="appr-left">{t("shell.approvals.left", { time: `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` })}</span>
      </div>
      <p className="appr-summary">{a.summary}</p>
      <p className="appr-meta">{t("shell.approvals.sessionNote")}</p>
      <p className="appr-meta">
        {t("shell.approvals.bot")}: {a.bot.name} · {t("shell.approvals.app")}: {a.app} · {t("shell.approvals.device")}: {a.device_name}
      </p>
      {asking ? (
        <form className="appr-pw" onSubmit={(e) => { e.preventDefault(); if (password && !busy) void decide("approve"); }}>
          <Input
            type="password" autoFocus autoComplete="current-password"
            aria-label={t("shell.approvals.password")} placeholder={t("shell.approvals.password")}
            value={password} onChange={(e) => setPassword(e.target.value)}
          />
          <Button variant="primary" size="compact" type="submit" disabled={!password} loading={busy}>
            {t("shell.approvals.confirm")}
          </Button>
          <Button variant="ghost" size="compact" type="button" disabled={busy}
            onClick={() => { setAsking(false); setPassword(""); setError(""); }}>
            {t("shell.approvals.cancel")}
          </Button>
        </form>
      ) : (
        <div className="appr-actions">
          <Button variant="primary" size="compact" disabled={busy} onClick={() => setAsking(true)}>{t("shell.approvals.approve")}</Button>
          <Button variant="secondary" size="compact" loading={busy} onClick={() => void decide("deny")}>{t("shell.approvals.deny")}</Button>
        </div>
      )}
      {error && <p className="appr-error" role="alert">{error}</p>}
    </div>
  );
}
