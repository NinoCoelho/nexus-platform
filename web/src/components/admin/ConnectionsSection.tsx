// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin > Connections: MCP servers (and, later, REST APIs) defined once by the
// admin and granted to groups. Secret values are write-only: the API returns a
// mask, and sending the mask back keeps the stored value.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, EmptyState, Skeleton, toast } from "../ui";

type Conn = {
  id: string;
  name: string;
  type: "mcp" | "api";
  enabled: boolean;
  config: Record<string, unknown>;
  has_secrets: boolean;
  access: string[];
};
type Group = { id: string; name: string };

type Op = { id: string; method: string; path: string; summary: string; read_only: boolean };
type AuthType = "none" | "bearer" | "header" | "query" | "basic" | "oauth2_client";

type Form = {
  type: "mcp" | "api";
  // api
  baseUrl: string;
  specUrl: string;
  spec: string;
  authType: AuthType;
  authName: string;
  authUser: string;
  secret: string;
  tokenUrl: string;
  clientId: string;
  allow: string[];
  ops: Op[];
  confirmMutating: boolean;
  // mcp
  readOnlyTools: string;
  name: string;
  transport: "stdio" | "sse" | "streamable-http";
  url: string;
  command: string;
  headers: string;
  env: string;
  auth: "none" | "oauth";
  enabled: boolean;
  access: string[];
};

const EMPTY: Form = {
  type: "mcp",
  baseUrl: "",
  specUrl: "",
  spec: "",
  authType: "none",
  authName: "",
  authUser: "",
  secret: "",
  tokenUrl: "",
  clientId: "",
  allow: [],
  ops: [],
  confirmMutating: true,
  readOnlyTools: "",
  name: "",
  transport: "streamable-http",
  url: "",
  command: "",
  headers: "",
  env: "",
  auth: "none",
  enabled: true,
  access: [],
};

const toLines = (m: unknown, sep: string): string =>
  Object.entries((m as Record<string, string>) ?? {})
    .map(([k, v]) => `${k}${sep}${v}`)
    .join("\n");

function fromLines(text: string, sep: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const i = line.indexOf(sep);
    if (i <= 0) continue;
    out[line.slice(0, i).trim()] = line.slice(i + sep.length).trim();
  }
  return out;
}

const SECRET_KEY: Record<string, string> = {
  bearer: "token", header: "api_key", query: "api_key", basic: "password", oauth2_client: "client_secret",
};

function formOf(c: Conn): Form {
  const cfg = c.config as Record<string, unknown>;
  const auth = (cfg.auth && typeof cfg.auth === "object" ? cfg.auth : {}) as Record<string, string>;
  const params = (cfg.auth_params ?? {}) as Record<string, string>;
  const authType = (c.type === "api" ? auth.type ?? "none" : "none") as AuthType;
  return {
    ...EMPTY,
    type: c.type,
    baseUrl: (cfg.base_url as string) ?? "",
    specUrl: (cfg.spec_url as string) ?? "",
    spec: typeof cfg.spec === "string" ? cfg.spec : "",
    authType,
    authName: auth.name ?? "",
    authUser: auth.username ?? "",
    secret: params[SECRET_KEY[authType]] ?? "",
    tokenUrl: auth.token_url ?? "",
    clientId: auth.client_id ?? "",
    allow: (cfg.allow as string[]) ?? [],
    confirmMutating: cfg.confirm_mutating !== false,
    readOnlyTools: ((cfg.read_only_tools as string[]) ?? []).join(", "),
    name: c.name,
    transport: (cfg.transport as Form["transport"]) ?? "streamable-http",
    url: (cfg.url as string) ?? "",
    command: ((cfg.command as string[]) ?? []).join(" "),
    headers: toLines(cfg.headers, ": "),
    env: toLines(cfg.env, "="),
    auth: c.type === "mcp" && cfg.auth === "oauth" ? "oauth" : "none",
    enabled: c.enabled,
    access: c.access,
  };
}

/** Checkbox + label on one line; the global input styles would otherwise stretch the box. */
function Check({ checked, onChange, children, title }: { checked: boolean; onChange: () => void; children: React.ReactNode; title?: string }) {
  return (
    <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }} title={title}>
      <input type="checkbox" checked={checked} onChange={onChange} style={{ width: "auto", margin: 0, flex: "none" }} />
      <span>{children}</span>
    </label>
  );
}

export default function ConnectionsSection() {
  const { t } = useT();
  const [conns, setConns] = useState<Conn[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<{ id: string | null; form: Form } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Conn | null>(null);

  const refresh = useCallback(async () => {
    setError("");
    try {
      const [c, g] = await Promise.all([
        api<Conn[]>("GET", "/admin/connections"),
        api<Group[]>("GET", "/admin/groups"),
      ]);
      setConns(c);
      setGroups(g);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const groupName = (id: string) => (id === "*" ? t("org.conn.allGroups") : groups.find((g) => g.id === id)?.name ?? id);

  async function save() {
    if (!editing) return;
    const f = editing.form;
    setError("");
    let config: Record<string, unknown>;
    if (f.type === "api") {
      config = { confirm_mutating: f.confirmMutating, allow: f.allow };
      if (f.baseUrl.trim()) config.base_url = f.baseUrl.trim();
      if (f.specUrl.trim()) config.spec_url = f.specUrl.trim();
      if (f.spec.trim()) config.spec = f.spec;
      const auth: Record<string, string> = { type: f.authType };
      if (f.authType === "header" || f.authType === "query") auth.name = f.authName.trim() || (f.authType === "header" ? "X-API-Key" : "api_key");
      if (f.authType === "basic") auth.username = f.authUser;
      if (f.authType === "oauth2_client") {
        auth.token_url = f.tokenUrl.trim();
        auth.client_id = f.clientId.trim();
      }
      config.auth = auth;
      if (f.authType !== "none" && f.secret) config.auth_params = { [SECRET_KEY[f.authType]]: f.secret };
    } else {
      config = { transport: f.transport, auth: f.auth };
      if (f.transport === "stdio") {
        config.command = f.command.split(/\s+/).filter(Boolean);
        config.env = fromLines(f.env, "=");
      } else {
        config.url = f.url.trim();
        config.headers = fromLines(f.headers, ":");
      }
      config.read_only_tools = f.readOnlyTools.split(",").map((x) => x.trim()).filter(Boolean);
    }
    try {
      const out = await api<{ id: string }>("PUT", "/admin/connections", {
        name: f.name.trim(),
        type: f.type,
        config,
        enabled: f.enabled,
      });
      await api("PUT", `/admin/connections/${out.id}/access`, { groups: f.access });
      setEditing(null);
      toast(t("org.conn.saved"));
      void refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function loadOps() {
    if (!editing) return;
    const f = editing.form;
    setError("");
    try {
      const out = await api<{ base_url: string; spec_url?: string; operations: Op[] }>("POST", "/admin/connections/inspect-api", {
        spec: f.spec.trim() || undefined,
        spec_url: f.specUrl.trim() || undefined,
        base_url: !f.spec.trim() && !f.specUrl.trim() ? f.baseUrl.trim() : undefined,
      });
      const allow = f.allow.length ? f.allow : out.operations.filter((o) => o.read_only).map((o) => o.id);
      set({ ops: out.operations, allow, baseUrl: f.baseUrl || out.base_url, specUrl: f.specUrl || out.spec_url || "" });
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function remove(c: Conn) {
    try {
      await api("DELETE", `/admin/connections/${c.id}`);
      setDeleteTarget(null);
      void refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function toggle(c: Conn) {
    try {
      await api("PATCH", `/admin/connections/${c.id}/enabled`, { enabled: !c.enabled });
      void refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const set = (patch: Partial<Form>) => editing && setEditing({ ...editing, form: { ...editing.form, ...patch } });
  const toggleGroup = (id: string) => {
    if (!editing) return;
    const cur = editing.form.access;
    set({ access: cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id] });
  };

  return (
    <section className="wide">
      <h2>{t("org.conn.title")}</h2>
      <div className="admin-toolbar">
        <Button variant="primary" size="compact" onClick={() => setEditing({ id: null, form: EMPTY })}>
          {t("org.conn.new")}
        </Button>
      </div>
      <p className="settings-help" style={{ marginTop: 0 }}>
        {t("org.conn.help")}
      </p>
      {error && <div className="banner">{error}</div>}

      {loading ? (
        <Skeleton style={{ height: 34 }} />
      ) : conns.length === 0 ? (
        <EmptyState
          message={t("org.conn.empty")}
          action={{ label: t("org.conn.new"), onClick: () => setEditing({ id: null, form: EMPTY }) }}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.common.name")}</th>
              <th>{t("org.common.type")}</th>
              <th>{t("org.conn.colAccess")}</th>
              <th>{t("org.conn.enabled")}</th>
              <th aria-label={t("org.common.actions")} />
            </tr>
          </thead>
          <tbody>
            {conns.map((c) => (
              <tr
                key={c.id}
                className="admin-row"
                tabIndex={0}
                onClick={() => setEditing({ id: c.id, form: formOf(c) })}
                onKeyDown={(e) => e.key === "Enter" && setEditing({ id: c.id, form: formOf(c) })}
              >
                <td>
                  <strong>{c.name}</strong>
                </td>
                <td className="muted">{c.type === "mcp" ? t("org.conn.typeMcp") : t("org.conn.typeApi")}</td>
                <td>
                  {c.access.length ? (
                    <span className="grant-chip">{c.access.map(groupName).join(", ")}</span>
                  ) : (
                    <span className="muted">{t("org.conn.noAccess")}</span>
                  )}
                </td>
                <td onClick={(e) => e.stopPropagation()}>
                  <input type="checkbox" checked={c.enabled} onChange={() => void toggle(c)} aria-label={c.name} style={{ width: "auto" }} />
                </td>
                <td className="admin-actions-cell">
                  <button
                    className="icon-btn danger"
                    title={t("org.conn.deleteTitle")}
                    onClick={(e) => {
                      e.stopPropagation();
                      setDeleteTarget(c);
                    }}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Dialog
        open={editing !== null}
        title={editing?.id ? t("org.conn.edit") : t("org.conn.new")}
        onClose={() => setEditing(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setEditing(null)}>
              {t("common.close")}
            </Button>
            <Button variant="primary" disabled={!editing?.form.name.trim()} onClick={() => void save()}>
              {t("common.save")}
            </Button>
          </>
        }
      >
        {editing && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12, minWidth: 0 }}>
            <label className="settings-field">
              <span>{t("org.common.name")}</span>
              <input
                value={editing.form.name}
                readOnly={editing.id !== null}
                onChange={(e) => set({ name: e.target.value })}
              />
            </label>
            <label className="settings-field">
              <span>{t("org.common.type")}</span>
              <select value={editing.form.type} disabled={editing.id !== null} onChange={(e) => set({ type: e.target.value as Form["type"] })}>
                <option value="mcp">{t("org.conn.typeMcp")}</option>
                <option value="api">{t("org.conn.typeApi")}</option>
              </select>
            </label>
            {editing.form.type === "api" ? (
              <>
            <label className="settings-field">
              <span>{t("org.conn.baseUrl")}</span>
              <input value={editing.form.baseUrl} placeholder="https://api.example.com/v1" onChange={(e) => set({ baseUrl: e.target.value })} />
            </label>
            <label className="settings-field">
              <span>{t("org.conn.specUrl")}</span>
              <input value={editing.form.specUrl} placeholder="https://…/openapi.json" onChange={(e) => set({ specUrl: e.target.value })} />
            </label>
            <label className="settings-field">
              <span>{t("org.conn.specPaste")}</span>
              <textarea rows={3} value={editing.form.spec} onChange={(e) => set({ spec: e.target.value })} />
            </label>
            <label className="settings-field">
              <span>{t("org.conn.authType")}</span>
              <select value={editing.form.authType} onChange={(e) => set({ authType: e.target.value as AuthType })}>
                <option value="none">{t("org.conn.authNone")}</option>
                <option value="bearer">Bearer token</option>
                <option value="header">API key (header)</option>
                <option value="query">API key (query)</option>
                <option value="basic">Basic</option>
                <option value="oauth2_client">OAuth2 client credentials</option>
              </select>
            </label>
            {(editing.form.authType === "header" || editing.form.authType === "query") && (
              <label className="settings-field">
                <span>{t("org.conn.authParamName")}</span>
                <input value={editing.form.authName} placeholder={editing.form.authType === "header" ? "X-API-Key" : "api_key"} onChange={(e) => set({ authName: e.target.value })} />
              </label>
            )}
            {editing.form.authType === "basic" && (
              <label className="settings-field">
                <span>{t("org.conn.authUser")}</span>
                <input value={editing.form.authUser} onChange={(e) => set({ authUser: e.target.value })} />
              </label>
            )}
            {editing.form.authType === "oauth2_client" && (
              <>
                <label className="settings-field">
                  <span>Token URL</span>
                  <input value={editing.form.tokenUrl} onChange={(e) => set({ tokenUrl: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>Client ID</span>
                  <input value={editing.form.clientId} onChange={(e) => set({ clientId: e.target.value })} />
                </label>
              </>
            )}
            {editing.form.authType !== "none" && (
              <label className="settings-field">
                <span>{t("org.conn.authSecret")}</span>
                <input type="password" value={editing.form.secret} onChange={(e) => set({ secret: e.target.value })} />
              </label>
            )}
            <div>
              <Button size="compact" onClick={() => void loadOps()}>{t("org.conn.loadOps")}</Button>
            </div>
            {editing.form.ops.length > 0 && (
              <fieldset className="settings-field">
                <legend>{t("org.conn.operations")}</legend>
                {editing.form.ops.map((o) => (
                  <Check
                    key={o.id}
                    checked={editing.form.allow.includes(o.id)}
                    onChange={() => set({ allow: editing.form.allow.includes(o.id) ? editing.form.allow.filter((x) => x !== o.id) : [...editing.form.allow, o.id] })}
                  >
                    <code>{o.method}</code> {o.path} {!o.read_only && <strong title={t("org.conn.mutatingHint")}>⚠</strong>}
                    <span className="muted"> {o.summary}</span>
                  </Check>
                ))}
              </fieldset>
            )}
            <Check checked={editing.form.confirmMutating} onChange={() => set({ confirmMutating: !editing.form.confirmMutating })}>
              {t("org.conn.confirmMutating")}
            </Check>
              </>
            ) : (
              <>
            <label className="settings-field">
              <span>{t("org.conn.transport")}</span>
              <select value={editing.form.transport} onChange={(e) => set({ transport: e.target.value as Form["transport"] })}>
                <option value="streamable-http">streamable-http</option>
                <option value="sse">sse</option>
                <option value="stdio">stdio</option>
              </select>
            </label>
            {editing.form.transport === "stdio" ? (
              <>
                <label className="settings-field">
                  <span>{t("org.conn.command")}</span>
                  <input value={editing.form.command} placeholder="npx -y @scope/server" onChange={(e) => set({ command: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.conn.env")}</span>
                  <textarea rows={3} value={editing.form.env} onChange={(e) => set({ env: e.target.value })} />
                </label>
              </>
            ) : (
              <>
                <label className="settings-field">
                  <span>{t("org.conn.url")}</span>
                  <input value={editing.form.url} placeholder="https://…/mcp" onChange={(e) => set({ url: e.target.value })} />
                </label>
                <label className="settings-field">
                  <span>{t("org.conn.auth")}</span>
                  <select value={editing.form.auth} onChange={(e) => set({ auth: e.target.value as Form["auth"] })}>
                    <option value="none">{t("org.conn.authNone")}</option>
                    <option value="oauth">{t("org.conn.authOauth")}</option>
                  </select>
                </label>
                <label className="settings-field">
                  <span>{t("org.conn.headers")}</span>
                  <textarea rows={3} value={editing.form.headers} onChange={(e) => set({ headers: e.target.value })} />
                </label>
              </>
            )}
                <label className="settings-field">
                  <span>{t("org.conn.readOnlyTools")}</span>
                  <input value={editing.form.readOnlyTools} placeholder="list_issues, get_issue" onChange={(e) => set({ readOnlyTools: e.target.value })} />
                </label>
              </>
            )}
            <p className="settings-help">{t("org.conn.secretHint")}</p>
            <fieldset className="settings-field">
              <legend>{t("org.conn.access")}</legend>
              {[{ id: "*", name: t("org.conn.allGroups") }, ...groups].map((g) => (
                <Check key={g.id} checked={editing.form.access.includes(g.id)} onChange={() => toggleGroup(g.id)}>
                  {g.name}
                </Check>
              ))}
            </fieldset>
            <Check checked={editing.form.enabled} onChange={() => set({ enabled: !editing.form.enabled })}>
              {t("org.conn.enabled")}
            </Check>
          </div>
        )}
      </Dialog>

      <ConfirmDialog
        open={deleteTarget !== null}
        destructive
        title={t("org.conn.deleteTitle")}
        message={deleteTarget ? t("org.conn.deleteBody", { name: deleteTarget.name }) : ""}
        confirmLabel={t("common.delete")}
        onConfirm={() => {
          if (deleteTarget) void remove(deleteTarget);
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </section>
  );
}
