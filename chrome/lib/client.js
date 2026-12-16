// Cliente HTTP do gateway. O token só acompanha requisições à ORIGEM
// configurada: o caminho é sempre relativo e a URL final é conferida.

import { t } from "./i18n.js";

export class ApiError extends Error {
  constructor(status, body) {
    super(`HTTP ${status}`);
    this.status = status;
    this.body = body;
  }
}

/** Mensagem (no idioma do painel) para erros comuns do gateway. */
export function describeError(err) {
  if (err instanceof ApiError) {
    if (err.status === 401) return t("net.sessionExpired");
    if (err.status === 403) return t("net.forbidden");
    if (err.status === 429) return t("net.tooMany");
    if (err.status >= 500) return t("net.server");
    const d = err.body && typeof err.body === "object" ? err.body.detail : "";
    return typeof d === "string" && d ? d : t("net.http", { status: err.status });
  }
  return t("net.unreachable");
}

async function readBody(res) {
  const text = await res.text();
  try {
    return JSON.parse(text);
  } catch (_) {
    return text;
  }
}

/**
 * @param getState  () => {origin, token}
 * @param opts.fetchImpl  fetch injetável (testes)
 * @param opts.onAuthLost  chamado em 401 de uma requisição autenticada
 */
export function createClient(getState, { fetchImpl, onAuthLost } = {}) {
  const doFetch = (...a) => (fetchImpl || globalThis.fetch)(...a);

  function urlFor(path, prefix) {
    const { origin } = getState();
    if (!origin) throw new Error("servidor não configurado");
    if (/^[a-z][a-z0-9+.-]*:|^\/\//i.test(path)) throw new Error("caminho deve ser relativo");
    const url = new URL(`${prefix}${path.startsWith("/") ? path : `/${path}`}`, origin);
    if (url.origin !== origin) throw new Error("origem inesperada");
    return url.href;
  }

  async function raw(path, { method = "GET", body, headers = {}, signal, prefix = "/api", auth = true } = {}) {
    const { token } = getState();
    const h = { ...headers };
    if (body !== undefined && !h["Content-Type"]) h["Content-Type"] = "application/json";
    if (auth && token) h.Authorization = `Bearer ${token}`;
    const res = await doFetch(urlFor(path, prefix), {
      method,
      headers: h,
      body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
      signal,
      credentials: "omit",
      cache: "no-store",
    });
    if (res.status === 401 && auth && onAuthLost) onAuthLost();
    return res;
  }

  /** Versão do manifest: o servidor a guarda por dispositivo e Configurações avisa se há uma mais nova. */
  function extVersion() {
    try {
      return globalThis.chrome?.runtime?.getManifest?.().version || undefined;
    } catch (_) {
      return undefined;
    }
  }

  async function json(path, opts) {
    const res = await raw(path, opts);
    if (res.status === 204) return null;
    const body = await readBody(res);
    if (!res.ok) throw new ApiError(res.status, body);
    return body;
  }

  return {
    raw,
    json,
    /** /api/<path> — encaminhado ao worker do usuário. */
    api: (path, opts) => raw(path, opts),
    /** Login: não envia token. Devolve {token, expires_at, user}. */
    login: (email, password) =>
      json("/auth/login", { method: "POST", body: { email, password }, prefix: "", auth: false }),
    me: () => json("/auth/me", { prefix: "" }),
    refresh: () => json("/ext/refresh", { method: "POST", prefix: "" }),
    /** Pareamento: código curto (XXXX-XXXX) → {device_token, token, expires_at, user}. Sem auth. */
    pair: (code, name) =>
      json("/ext/pair", { method: "POST", prefix: "", auth: false, body: { code, name, client_version: extVersion() } }),
    /** Renovação silenciosa de quem está pareado: token de dispositivo → JWT curto. Sem auth. */
    deviceToken: (deviceToken) =>
      json("/ext/device-token", {
        method: "POST", prefix: "", auth: false,
        body: { device_token: deviceToken, client_version: extVersion() },
      }),
    /** "Sair": revoga este dispositivo no servidor. Sem auth (o segredo é o próprio token). */
    unpair: (deviceToken) =>
      json("/ext/unpair", { method: "POST", prefix: "", auth: false, body: { device_token: deviceToken } }),
    ping: (clientId) => json(`/ext/ping?client=${encodeURIComponent(clientId)}`, { prefix: "" }),
    commands: (clientId, signal, wait = 25) =>
      json(`/ext/commands?client=${encodeURIComponent(clientId)}&wait=${wait}`, { prefix: "", signal }),
    sendResult: (id, payload) =>
      json("/ext/results", { method: "POST", prefix: "", body: { id, ...payload } }),
  };
}
