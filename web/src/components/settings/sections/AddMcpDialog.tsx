// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Add/Edit MCP server" dialog: remote (URL + OAuth/token), local (command)
// or paste JSON (mcpServers format from Claude Desktop/Cursor/VS Code).
//
// Sensitive values (headers/env) travel as plain text only while typing; the server
// moves them to the secrets vault and returns masks — when editing, the mask means
// "keep the stored value".

import { useEffect, useState } from "react";
import { Plus, X } from "lucide-react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";
import { Input } from "../../Input";
import { Tabs } from "../../Tabs";
import { Dialog } from "../../ui";
import { openOauthPopup, runOauth } from "./mcpOauth";

export type McpEntry = {
  transport: "stdio" | "sse" | "streamable-http";
  command: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  enabled: boolean;
  auth: "none" | "oauth";
};

/** Prefill (recommended item) or existing entry (edit). */
export type McpDraft = Partial<McpEntry> & { name?: string };

type Row = { k: string; v: string };
type Preview = { name: string; entry: McpEntry | null; error: string | null; exists: boolean; pick: boolean };
type TestRes = { ok: boolean; tool_count: number; tools: string[]; error?: string | null; needs_auth?: boolean };

const MASK = "••••••••";
const SENSITIVE = /auth|token|key|secret|passw|cookie|credential/i;
const SUGGEST = /[^A-Za-z0-9_-]+/g;

const toRows = (d?: Record<string, string>): Row[] => Object.entries(d ?? {}).map(([k, v]) => ({ k, v }));
const fromRows = (rows: Row[]): Record<string, string> =>
  Object.fromEntries(rows.filter((r) => r.k.trim()).map((r) => [r.k.trim(), r.v]));

// Divide "cmd --a 'b c'" respeitando aspas simples/duplas.
function splitCommand(s: string): string[] {
  return (s.match(/"[^"]*"|'[^']*'|\S+/g) ?? []).map((p) => p.replace(/^(["'])(.*)\1$/, "$2"));
}
const joinCommand = (c: string[]) => c.map((p) => (/\s/.test(p) ? JSON.stringify(p) : p)).join(" ");

function RowsEditor({ rows, onChange, kLabel, vLabel, addLabel }: {
  rows: Row[]; onChange: (r: Row[]) => void; kLabel: string; vLabel: string; addLabel: string;
}) {
  const set = (i: number, patch: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="settings-form" style={{ flexDirection: "column", alignItems: "stretch", gap: 6 }}>
      {rows.map((r, i) => (
        <div key={i} style={{ display: "flex", gap: 6 }}>
          <Input aria-label={kLabel} placeholder={kLabel} value={r.k} onChange={(e) => set(i, { k: e.target.value })} />
          <Input aria-label={vLabel} placeholder={vLabel} value={r.v} autoComplete="off"
            type={SENSITIVE.test(r.k) ? "password" : "text"} onChange={(e) => set(i, { v: e.target.value })} />
          <button type="button" className="icon-btn" aria-label="×" onClick={() => onChange(rows.filter((_, j) => j !== i))}><X size={13} /></button>
        </div>
      ))}
      <div><Button size="compact" variant="ghost" onClick={() => onChange([...rows, { k: "", v: "" }])}><Plus size={13} /> {addLabel}</Button></div>
    </div>
  );
}

export function AddMcpDialog({ open, draft, editing, onClose, onSaved }: {
  open: boolean;
  draft?: McpDraft;
  /** name of the server being edited (the name does not change). */
  editing?: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useT();
  const [tab, setTab] = useState("remote");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [transport, setTransport] = useState<"auto" | "streamable-http" | "sse">("auto");
  const [authMode, setAuthMode] = useState<"none" | "oauth" | "header">("none");
  const [token, setToken] = useState("");
  const [headers, setHeaders] = useState<Row[]>([]);
  const [command, setCommand] = useState("");
  const [env, setEnv] = useState<Row[]>([]);
  const [json, setJson] = useState("");
  const [preview, setPreview] = useState<Preview[]>([]);
  const [test, setTest] = useState<TestRes | null>(null);
  const [detected, setDetected] = useState<"streamable-http" | "sse" | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    const d = draft ?? {};
    const hs = { ...(d.headers ?? {}) };
    const hasAuthHeader = "Authorization" in hs;
    const tok = hasAuthHeader ? hs["Authorization"] : "";
    delete hs["Authorization"];
    setTab(d.transport === "stdio" ? "local" : "remote");
    setName(editing ?? d.name ?? "");
    setUrl(d.url ?? "");
    setTransport(d.transport && d.transport !== "stdio" ? d.transport : "auto");
    setAuthMode(d.auth === "oauth" ? "oauth" : hasAuthHeader ? "header" : "none");
    setToken(tok);
    setHeaders(toRows(hs));
    setCommand(joinCommand(d.command ?? []));
    setEnv(toRows(d.env));
    setJson(""); setPreview([]); setTest(null); setDetected(null); setError(""); setBusy("");
  }, [open, draft, editing]);

  const entryFromForm = (tr?: "streamable-http" | "sse"): McpEntry => {
    if (tab === "local") {
      return { transport: "stdio", command: splitCommand(command), env: fromRows(env), url: "", headers: {}, enabled: draft?.enabled ?? true, auth: "none" };
    }
    const hs = fromRows(headers);
    if (authMode === "header" && token) hs["Authorization"] = token === MASK || /\s/.test(token) ? token : `Bearer ${token}`;
    const eff = tr ?? (transport === "auto" ? detected ?? (/\/sse\/?$/.test(url.trim()) ? "sse" : "streamable-http") : transport);
    return { transport: eff, command: [], env: {}, url: url.trim(), headers: hs, enabled: draft?.enabled ?? true, auth: authMode === "oauth" ? "oauth" : "none" };
  };

  const runTest = async () => {
    setBusy("test"); setError(""); setTest(null);
    try {
      const attempt = (tr?: "streamable-http" | "sse") => {
        const e = entryFromForm(tr);
        return api<TestRes>("POST", "/api/mcp/test", { ...e, name: editing ?? (name.trim() || "test") });
      };
      if (tab === "remote" && transport === "auto") {
        let r = await attempt("streamable-http");
        let used: "streamable-http" | "sse" = "streamable-http";
        if (!r.ok && !r.needs_auth) {
          const r2 = await attempt("sse");
          if (r2.ok) { r = r2; used = "sse"; }
        }
        setDetected(r.ok ? used : null);
        setTest(r);
      } else {
        setTest(await attempt());
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const put = async (n: string, entry: McpEntry) => {
    await api("PUT", `/api/mcp/config/${encodeURIComponent(n)}`, entry);
  };

  const save = async () => {
    const n = (editing ?? name).trim();
    if (!n) { setError(t("settings.mcp.nameRequired")); return; }
    const entry = entryFromForm();
    const popup = entry.auth === "oauth" ? openOauthPopup() : null; // dentro do clique
    setBusy("save"); setError("");
    try {
      await put(n, entry);
      if (entry.auth === "oauth") await runOauth(n, popup);
      onSaved();
      onClose();
    } catch (e) {
      popup?.close();
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const doPreview = async () => {
    setBusy("preview"); setError("");
    try {
      const body = JSON.parse(json);
      const r = await api<{ servers: Omit<Preview, "pick">[] }>("POST", "/api/mcp/import", body);
      setPreview(r.servers.map((s) => ({ ...s, pick: !s.error })));
    } catch (e) {
      setError(e instanceof SyntaxError ? t("settings.mcp.invalidJson") : errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const saveImported = async () => {
    setBusy("save"); setError("");
    try {
      for (const p of preview.filter((x) => x.pick && x.entry)) await put(p.name, p.entry as McpEntry);
      onSaved();
      onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy("");
    }
  };

  const picked = preview.filter((p) => p.pick && p.entry).length;
  const canSave = tab === "local" ? command.trim() !== "" : url.trim() !== "";
  // hosted GitHub MCP: no dynamic OAuth registration — hint PAT/header only there.
  const isGithub = /github/i.test(`${name} ${url}`);

  return (
    <Dialog
      open={open}
      wide
      title={t(editing ? "settings.mcp.editTitle" : "settings.mcp.addTitle")}
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          {tab === "json" ? (
            <>
              <Button disabled={busy !== "" || !json.trim()} onClick={() => void doPreview()}>{t("settings.mcp.preview")}</Button>
              <Button variant="primary" loading={busy === "save"} disabled={busy !== "" || picked === 0} onClick={() => void saveImported()}>
                {t("settings.mcp.importN", { n: picked })}
              </Button>
            </>
          ) : (
            <>
              <Button loading={busy === "test"} disabled={busy !== "" || !canSave} onClick={() => void runTest()}>{t("settings.mcp.test")}</Button>
              <Button variant="primary" loading={busy === "save"} disabled={busy !== "" || !canSave} onClick={() => void save()}>{t("settings.mcp.save")}</Button>
            </>
          )}
        </>
      }
    >
      {error && <div className="banner">{error}</div>}
      {!editing && tab !== "json" && (
        <Input label={t("settings.mcp.name")} help={t("settings.mcp.nameHelp")} value={name}
          onChange={(e) => setName(e.target.value.replace(SUGGEST, "-"))} placeholder="github" />
      )}
      <Tabs
        label={t("settings.mcp.addTitle")}
        active={tab}
        onChange={(id) => { setTab(id); setTest(null); setError(""); }}
        tabs={[
          { id: "remote", label: t("settings.mcp.tabRemote") },
          { id: "local", label: t("settings.mcp.tabLocal") },
          ...(editing ? [] : [{ id: "json", label: t("settings.mcp.tabJson") }]),
        ]}
      >
        {tab === "remote" && (
          <div className="settings-form" style={{ flexDirection: "column", alignItems: "stretch", gap: 10 }}>
            <Input label={t("settings.mcp.url")} value={url} onChange={(e) => { setUrl(e.target.value); setDetected(null); }} placeholder="https://mcp.example.com/mcp" />
            <label className="muted">{t("settings.mcp.transport")}
              <select className="input" value={transport} onChange={(e) => { setTransport(e.target.value as typeof transport); setDetected(null); }}>
                <option value="auto">{t("settings.mcp.transportAuto")}</option>
                <option value="streamable-http">streamable-http</option>
                <option value="sse">sse</option>
              </select>
            </label>
            <label className="muted">{t("settings.mcp.authMode")}
              <select className="input" value={authMode} onChange={(e) => setAuthMode(e.target.value as typeof authMode)}>
                <option value="none">{t("settings.mcp.authNone")}</option>
                <option value="oauth">{t("settings.mcp.authOauth")}</option>
                <option value="header">{t("settings.mcp.authHeader")}</option>
              </select>
            </label>
            {authMode === "oauth" && <p className="muted settings-help">{t("settings.mcp.oauthHelp")}</p>}
            {authMode === "oauth" && isGithub && <p className="muted settings-help">{t("settings.mcp.oauthGithubNote")}</p>}
            {authMode === "header" && (
              <>
                <Input label={t("settings.mcp.token")} help={t("settings.mcp.tokenHelp")} type="password" autoComplete="off"
                  value={token} onChange={(e) => setToken(e.target.value)} />
                {isGithub && <p className="muted settings-help">{t("settings.mcp.tokenGithubHint")}</p>}
              </>
            )}
            <div>
              <span className="muted">{t("settings.mcp.headers")}</span>
              <RowsEditor rows={headers} onChange={setHeaders} kLabel={t("settings.mcp.rowName")} vLabel={t("settings.mcp.rowValue")} addLabel={t("settings.mcp.addRow")} />
            </div>
          </div>
        )}
        {tab === "local" && (
          <div className="settings-form" style={{ flexDirection: "column", alignItems: "stretch", gap: 10 }}>
            <Input label={t("settings.mcp.command")} help={t("settings.mcp.commandHelp")} value={command}
              onChange={(e) => setCommand(e.target.value)} placeholder="npx -y @modelcontextprotocol/server-memory" />
            <div>
              <span className="muted">{t("settings.mcp.env")}</span>
              <RowsEditor rows={env} onChange={setEnv} kLabel={t("settings.mcp.rowName")} vLabel={t("settings.mcp.rowValue")} addLabel={t("settings.mcp.addRow")} />
            </div>
          </div>
        )}
        {tab === "json" && (
          <div className="settings-form" style={{ flexDirection: "column", alignItems: "stretch", gap: 10 }}>
            <p className="muted settings-help">{t("settings.mcp.jsonHelp")}</p>
            <textarea className="input mono" rows={8} value={json} spellCheck={false}
              onChange={(e) => { setJson(e.target.value); setPreview([]); }}
              placeholder={'{\n  "mcpServers": {\n    "memory": { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"] }\n  }\n}'} />
            {preview.map((p, i) => (
              <label key={p.name + i} className="cred-item" style={{ cursor: "pointer" }}>
                <input type="checkbox" checked={p.pick} disabled={!p.entry}
                  onChange={(e) => setPreview(preview.map((x, j) => (j === i ? { ...x, pick: e.target.checked } : x)))} />
                <span className="cred-name">{p.name}</span>
                {p.entry && <span className="cred-kind">{p.entry.transport}</span>}
                {p.entry && <code className="cred-host mono">{p.entry.url || joinCommand(p.entry.command)}</code>}
                {p.exists && <span className="cred-origin">{t("settings.mcp.willReplace")}</span>}
                {p.error && <span className="muted">{p.error}</span>}
              </label>
            ))}
          </div>
        )}
      </Tabs>
      {test && tab !== "json" && (
        <div className={test.ok ? "muted" : "banner"} style={{ marginTop: 10 }} role="status">
          {test.ok
            ? `${t("settings.mcp.testOk", { n: test.tool_count })}${test.tools.length ? ` — ${test.tools.slice(0, 8).join(", ")}${test.tools.length > 8 ? "…" : ""}` : ""}${detected ? ` (${detected})` : ""}`
            : test.needs_auth
              ? t("settings.mcp.testNeedsAuth")
              : t("settings.mcp.testFail", { error: test.error ?? "" })}
        </div>
      )}
    </Dialog>
  );
}
