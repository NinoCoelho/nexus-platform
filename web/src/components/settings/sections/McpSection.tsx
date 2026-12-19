// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Seção "MCP" do diálogo de configurações.
//
// Lista os servidores MCP configurados no worker (status, reconectar), aplica o
// config.toml sem reiniciar (reload) e atualiza o registro de ferramentas (refresh).
// Busca os próprios dados: /api/mcp/config (todas as entradas, inclusive desativadas),
// /api/mcp/servers (estado ao vivo; 503 = nenhum configurado) e a lista curada de
// sugestões em /api/mcp/recommended. Adicionar/editar/remover/ativar grava o config e
// recarrega o MCP; "Autorizar" abre o fluxo OAuth num popup.

import { useEffect, useState } from "react";
import { KeyRound, Pencil, Plug, Plus, RotateCcw, Trash2 } from "lucide-react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";
import { ConfirmDialog } from "../../ui";
import { AddMcpDialog, type McpDraft, type McpEntry } from "./AddMcpDialog";
import { openOauthPopup, runOauth } from "./mcpOauth";

type McpServer = { name: string; connected: boolean; tool_count?: number; needs_auth?: boolean };
type Recommended = {
  id: string; name: string; description: string; host: string; match: string[];
  transport?: McpEntry["transport"]; url?: string; command?: string[]; auth?: McpEntry["auth"];
};

export function McpSection() {
  const { t } = useT();
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [configs, setConfigs] = useState<Record<string, McpEntry>>({});
  const [dialog, setDialog] = useState<{ draft?: McpDraft; editing?: string } | null>(null);
  const [removing, setRemoving] = useState("");
  const [recs, setRecs] = useState<Recommended[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = async () => {
    try {
      const [sv, rc, cf] = await Promise.all([
        // 503 = MCP sem nenhum servidor configurado: a seção mostra só as sugestões.
        api<McpServer[]>("GET", "/api/mcp/servers").catch(() => [] as McpServer[]),
        api<{ recommended: Recommended[] }>("GET", "/api/mcp/recommended"),
        api<{ servers: Record<string, McpEntry> }>("GET", "/api/mcp/config"),
      ]);
      setConfigs(cf.servers ?? {});
      setServers(sv);
      setRecs(rc.recommended ?? []);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  useEffect(() => { void load(); }, []);

  const act = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    setError("");
    try {
      await fn();
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const live = new Map((servers ?? []).map((s) => [s.name, s]));
  const configured = Object.keys(configs);
  const names = configured.map((n) => n.toLowerCase());
  const notConfigured = recs.filter((r) => !r.match.some((m) => names.some((n) => n.includes(m.toLowerCase()))));

  const authorize = (name: string) => {
    const popup = openOauthPopup(); // aberto dentro do clique, senão o navegador bloqueia
    void act(`auth:${name}`, async () => { await runOauth(name, popup); });
  };
  const toggle = (name: string, enabled: boolean) =>
    act(`en:${name}`, async () => { await api("PATCH", `/api/mcp/config/${encodeURIComponent(name)}/enabled`, { enabled }); });

  return (
    <>
      {error && <div className="banner">{error}</div>}

      <section className="settings-section">
        <h3>{t("settings.mcp.title")}</h3>
        <p className="muted settings-help">{t("settings.mcp.help")}</p>
        <div className="cred-list">
          {configured.map((name) => {
            const cfg = configs[name];
            const s = live.get(name);
            const connected = !!s?.connected;
            const needsAuth = cfg.enabled && cfg.auth === "oauth" && !connected;
            return (
              <div key={name} className="cred-item">
                <Plug size={14} />
                <span className="cred-name">{name}</span>
                <span className={`cred-origin ${connected ? "user" : ""}`}>
                  {t(!cfg.enabled ? "settings.mcp.off" : connected ? "settings.mcp.connected" : needsAuth ? "settings.mcp.needsAuth" : "settings.mcp.disconnected")}
                </span>
                {typeof s?.tool_count === "number" && <span className="cred-kind">{t("settings.mcp.tools", { n: s.tool_count })}</span>}
                {needsAuth && (
                  <Button size="compact" variant="primary" disabled={busy !== ""} onClick={() => authorize(name)}>
                    <KeyRound size={13} /> {t("settings.mcp.authorize")}
                  </Button>
                )}
                <label className="muted" title={t("settings.mcp.enabled")}>
                  <input type="checkbox" checked={cfg.enabled} disabled={busy !== ""} aria-label={t("settings.mcp.enabledNamed", { name })}
                    onChange={(e) => void toggle(name, e.target.checked)} />
                </label>
                {cfg.enabled && (
                  <button className="icon-btn" disabled={busy !== ""} title={t("settings.mcp.reconnect")} aria-label={t("settings.mcp.reconnectNamed", { name })}
                    onClick={() => void act(`re:${name}`, async () => { await api("POST", `/api/mcp/servers/${encodeURIComponent(name)}/reconnect`); })}>
                    <RotateCcw size={13} />
                  </button>
                )}
                <button className="icon-btn" disabled={busy !== ""} title={t("settings.mcp.edit")} aria-label={t("settings.mcp.editNamed", { name })}
                  onClick={() => setDialog({ draft: { ...cfg, name }, editing: name })}>
                  <Pencil size={13} />
                </button>
                <button className="icon-btn" disabled={busy !== ""} title={t("settings.mcp.remove")} aria-label={t("settings.mcp.removeNamed", { name })}
                  onClick={() => setRemoving(name)}>
                  <Trash2 size={13} />
                </button>
              </div>
            );
          })}
          {servers !== null && configured.length === 0 && <p className="muted">{t("settings.mcp.empty")}</p>}
        </div>
        <div className="set-actions">
          <Button variant="primary" disabled={busy !== ""} onClick={() => setDialog({})}><Plus size={13} /> {t("settings.mcp.add")}</Button>
          <Button disabled={busy !== ""} onClick={() => void act("reload", async () => { await api("POST", "/api/mcp/reload"); })}>{t("settings.mcp.reload")}</Button>
          <Button disabled={busy !== ""} onClick={() => void act("refresh", async () => { await api("POST", "/api/mcp/refresh"); })}>{t("settings.mcp.refresh")}</Button>
        </div>
      </section>

      <section className="settings-section">
        <h3>{t("settings.mcp.recommended")}</h3>
        <p className="muted settings-help">{t("settings.mcp.recHelp")}</p>
        <div className="cred-list">
          {notConfigured.map((r) => (
            <div key={r.id} className="cred-item">
              <Plug size={14} />
              <span className="cred-name">{r.name}</span>
              <span className="cred-kind">{r.description}</span>
              <code className="cred-host mono">{r.host}</code>
              <Button size="compact" disabled={busy !== ""}
                onClick={() => setDialog({ draft: { name: r.id, transport: r.transport, url: r.url, command: r.command, auth: r.auth } })}>
                {t("settings.mcp.connect")}
              </Button>
            </div>
          ))}
          {recs.length > 0 && notConfigured.length === 0 && <p className="muted">{t("settings.mcp.allConnected")}</p>}
        </div>
      </section>

      <AddMcpDialog
        open={dialog !== null}
        draft={dialog?.draft}
        editing={dialog?.editing}
        onClose={() => setDialog(null)}
        onSaved={() => void load()}
      />
      <ConfirmDialog
        open={removing !== ""}
        destructive
        title={t("settings.mcp.removeTitle")}
        message={t("settings.mcp.removeConfirm", { name: removing })}
        confirmLabel={t("settings.mcp.remove")}
        onClose={() => setRemoving("")}
        onConfirm={() => void act(`rm:${removing}`, async () => { await api("DELETE", `/api/mcp/config/${encodeURIComponent(removing)}`); })}
      />
    </>
  );
}
