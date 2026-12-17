// Seção "MCP" do diálogo de configurações.
//
// Lista os servidores MCP configurados no worker (status, reconectar), aplica o
// config.toml sem reiniciar (reload) e atualiza o registro de ferramentas (refresh).
// Busca os próprios dados: /api/mcp/servers (503 = nenhum configurado) e a lista
// curada de sugestões em /api/mcp/recommended.

import { useEffect, useState } from "react";
import { Plug, RotateCcw } from "lucide-react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";

type McpServer = { name: string; connected: boolean; tool_count?: number };
type Recommended = { id: string; name: string; description: string; host: string; match: string[] };

export function McpSection() {
  const { t } = useT();
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [recs, setRecs] = useState<Recommended[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = async () => {
    try {
      const [sv, rc] = await Promise.all([
        // 503 = MCP sem nenhum servidor configurado: a seção mostra só as sugestões.
        api<McpServer[]>("GET", "/api/mcp/servers").catch(() => [] as McpServer[]),
        api<{ recommended: Recommended[] }>("GET", "/api/mcp/recommended"),
      ]);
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

  const names = (servers ?? []).map((s) => s.name.toLowerCase());
  const notConfigured = recs.filter((r) => !r.match.some((m) => names.some((n) => n.includes(m.toLowerCase()))));

  return (
    <>
      {error && <div className="banner">{error}</div>}

      <section className="settings-section">
        <h3>{t("settings.mcp.title")}</h3>
        <p className="muted settings-help">{t("settings.mcp.help")}</p>
        <div className="cred-list">
          {(servers ?? []).map((s) => (
            <div key={s.name} className="cred-item">
              <Plug size={14} />
              <span className="cred-name">{s.name}</span>
              <span className={`cred-origin ${s.connected ? "user" : ""}`}>{t(s.connected ? "settings.mcp.connected" : "settings.mcp.disconnected")}</span>
              {typeof s.tool_count === "number" && <span className="cred-kind">{t("settings.mcp.tools", { n: s.tool_count })}</span>}
              <button className="icon-btn" disabled={busy !== ""} title={t("settings.mcp.reconnect")} aria-label={t("settings.mcp.reconnectNamed", { name: s.name })}
                onClick={() => void act(`re:${s.name}`, async () => { await api("POST", `/api/mcp/servers/${encodeURIComponent(s.name)}/reconnect`); })}>
                <RotateCcw size={13} />
              </button>
            </div>
          ))}
          {servers !== null && servers.length === 0 && <p className="muted">{t("settings.mcp.empty")}</p>}
        </div>
        <div className="settings-form">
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
            </div>
          ))}
          {recs.length > 0 && notConfigured.length === 0 && <p className="muted">{t("settings.mcp.allConnected")}</p>}
        </div>
      </section>
    </>
  );
}
