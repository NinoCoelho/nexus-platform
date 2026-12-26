// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure part of Admin > Connections: stored config <-> form. Saving starts from the stored
// config, so what the form does not show (operations, timeout_s, extra headers...) survives.

type Config = Record<string, unknown>;

export type Conn = {
  id: string;
  name: string;
  type: "mcp" | "api";
  enabled: boolean;
  config: Record<string, unknown>;
  has_secrets: boolean;
  access: string[];
};
export type Op = { id: string; method: string; path: string; summary: string; read_only: boolean };
export type AuthType = "none" | "bearer" | "header" | "query" | "basic" | "oauth2_client";

export type Form = {
  original: Config; // as stored: what the form does not show is kept on save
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
  scope: string;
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

export const EMPTY: Form = {
  original: {},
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
  scope: "",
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

const specText = (spec: unknown): string =>
  typeof spec === "string" ? spec : spec && typeof spec === "object" ? JSON.stringify(spec, null, 2) : "";

/** One argument per line. A lone argument with spaces is quoted, or it would read as a command line. */
export function commandText(command: unknown): string {
  const args = Array.isArray(command) ? command.map(String) : [];
  return args.length === 1 && /[\s"']/.test(args[0]) ? `"${args[0].replace(/["\\]/g, "\\$&")}"` : args.join("\n");
}

/** Several lines = one argument each, verbatim. One line = a command line, split like a shell does. */
export function parseCommand(text: string): string[] {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  if (lines.length !== 1) return lines;
  const out: string[] = [];
  let cur = "", quote = "", started = false;
  const s = lines[0];
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (quote) {
      if (c === quote) quote = "";
      else if (c === "\\" && quote === '"' && (s[i + 1] === '"' || s[i + 1] === "\\")) cur += s[++i];
      else cur += c;
    } else if (c === '"' || c === "'") {
      quote = c;
      started = true;
    } else if (/\s/.test(c)) {
      if (cur || started) out.push(cur);
      cur = "";
      started = false;
    } else cur += c;
  }
  if (cur || started) out.push(cur);
  return out.filter(Boolean);
}

const SECRET_KEY: Record<string, string> = {
  bearer: "token", header: "api_key", query: "api_key", basic: "password", oauth2_client: "client_secret",
};

export function formOf(c: Conn): Form {
  const cfg = c.config as Record<string, unknown>;
  const auth = (cfg.auth && typeof cfg.auth === "object" ? cfg.auth : {}) as Record<string, string>;
  const params = (cfg.auth_params ?? {}) as Record<string, string>;
  const authType = (c.type === "api" ? auth.type ?? "none" : "none") as AuthType;
  return {
    ...EMPTY,
    original: cfg,
    type: c.type,
    baseUrl: (cfg.base_url as string) ?? "",
    specUrl: (cfg.spec_url as string) ?? "",
    spec: specText(cfg.spec),
    authType,
    authName: auth.name ?? "",
    authUser: auth.username ?? "",
    secret: params[SECRET_KEY[authType]] ?? "",
    tokenUrl: auth.token_url ?? "",
    clientId: auth.client_id ?? "",
    scope: auth.scope ?? "",
    allow: (cfg.allow as string[]) ?? [],
    confirmMutating: cfg.confirm_mutating !== false,
    readOnlyTools: ((cfg.read_only_tools as string[]) ?? []).join(", "),
    name: c.name,
    transport: (cfg.transport as Form["transport"]) ?? "streamable-http",
    url: (cfg.url as string) ?? "",
    command: commandText(cfg.command),
    headers: toLines(cfg.headers, ": "),
    env: toLines(cfg.env, "="),
    auth: c.type === "mcp" && cfg.auth === "oauth" ? "oauth" : "none",
    enabled: c.enabled,
    access: c.access,
  };
}

const put = (cfg: Config, key: string, value: unknown) => {
  const empty = value === undefined || value === "" || (typeof value === "object" && value !== null && Object.keys(value).length === 0);
  if (empty) delete cfg[key];
  else cfg[key] = value;
};

/** The config to send: the stored one with the form's fields applied over it. */
export function configOf(f: Form): Config {
  const cfg: Config = { ...f.original };
  if (f.type === "api") {
    cfg.confirm_mutating = f.confirmMutating;
    cfg.allow = f.allow;
    put(cfg, "base_url", f.baseUrl.trim());
    put(cfg, "spec_url", f.specUrl.trim());
    if (f.spec !== specText(f.original.spec)) put(cfg, "spec", f.spec.trim() ? f.spec : "");
    const before = (f.original.auth && typeof f.original.auth === "object" ? f.original.auth : {}) as Config;
    const same = (before.type ?? "none") === f.authType; // another kind of login keeps nothing of the old one
    const auth: Config = { ...(same ? before : {}), type: f.authType };
    if (f.authType === "header" || f.authType === "query") auth.name = f.authName.trim() || (f.authType === "header" ? "X-API-Key" : "api_key");
    if (f.authType === "basic") auth.username = f.authUser;
    if (f.authType === "oauth2_client") {
      auth.token_url = f.tokenUrl.trim();
      auth.client_id = f.clientId.trim();
      put(auth, "scope", f.scope.trim());
    }
    cfg.auth = auth;
    const params: Config = same ? { ...((f.original.auth_params as Config) ?? {}) } : {};
    if (f.authType !== "none") put(params, SECRET_KEY[f.authType], f.secret);
    put(cfg, "auth_params", params);
    return cfg;
  }
  cfg.transport = f.transport;
  if (f.transport === "stdio") {
    delete cfg.url;
    delete cfg.headers;
    cfg.auth = "none";
    if (f.command !== commandText(f.original.command)) cfg.command = parseCommand(f.command);
    if (f.env !== toLines(f.original.env, "=")) put(cfg, "env", fromLines(f.env, "="));
  } else {
    delete cfg.command;
    delete cfg.env;
    cfg.auth = f.auth;
    cfg.url = f.url.trim();
    if (f.headers !== toLines(f.original.headers, ": ")) put(cfg, "headers", fromLines(f.headers, ":"));
  }
  put(cfg, "read_only_tools", f.readOnlyTools.split(",").map((x) => x.trim()).filter(Boolean));
  return cfg;
}
