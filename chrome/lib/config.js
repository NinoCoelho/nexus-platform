// Remote configuration: server origin + session (token). The token lives in
// chrome.storage.session (gone when the browser closes) unless the user
// checks "stay signed in" — then it goes to storage.local. Origin and email stay
// in storage.local.

import { t } from "./i18n.js";

export const KEYS = {
  origin: "nxOrigin",
  email: "nxEmail",
  remember: "nxRemember",
  token: "nxToken",
  expiresAt: "nxTokenExp",
  user: "nxUser",
  // Device token (pairing): the extension's only persistent secret.
  // storage.local only; removed on "Sign out" (which also revokes it on the server).
  device: "nxDevice",
};

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

/**
 * Validates and normalizes the server origin. https required, except
 * localhost/127.0.0.1 (development). Returns {origin} or {error}.
 */
export function normalizeOrigin(input) {
  let raw = String(input || "").trim();
  if (!raw) return { error: t("origin.empty") };
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(raw)) {
    const host = raw.split(/[/:]/)[0].toLowerCase();
    raw = (LOCAL_HOSTS.has(host) ? "http://" : "https://") + raw;
  }
  let url;
  try {
    url = new URL(raw);
  } catch (_) {
    return { error: t("origin.invalid") };
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    return { error: t("origin.protocol") };
  }
  if (url.username || url.password) return { error: t("origin.credentials") };
  if (url.protocol === "http:" && !LOCAL_HOSTS.has(url.hostname)) {
    return { error: t("origin.https") };
  }
  return { origin: url.origin };
}

/** Host permission pattern for the origin (no port: Chrome ignores the port). */
export function originPattern(origin) {
  const u = new URL(origin);
  return `${u.protocol}//${u.hostname}/*`;
}

/** Store over chrome.storage areas (injectable for tests). */
export function createConfigStore({ local, session }) {
  const sessionArea = session || local;
  return {
    async load() {
      const l = await local.get([
        KEYS.origin, KEYS.email, KEYS.remember, KEYS.token, KEYS.expiresAt, KEYS.user, KEYS.device,
      ]);
      const s = session ? await session.get([KEYS.token, KEYS.expiresAt, KEYS.user]) : {};
      const remember = Boolean(l[KEYS.remember]);
      const src = remember ? l : s;
      return {
        origin: l[KEYS.origin] || "",
        email: l[KEYS.email] || "",
        remember,
        token: src[KEYS.token] || "",
        expiresAt: src[KEYS.expiresAt] || "",
        user: src[KEYS.user] || null,
        deviceToken: l[KEYS.device] || "",
      };
    },
    async saveDevice(deviceToken) {
      await local.set({ [KEYS.device]: deviceToken });
    },
    async clearDevice() {
      await local.remove([KEYS.device]);
    },
    async setOrigin(origin) {
      await local.set({ [KEYS.origin]: origin });
    },
    async saveSession({ token, expiresAt, user }, { email, remember }) {
      const entry = { [KEYS.token]: token, [KEYS.expiresAt]: expiresAt || "", [KEYS.user]: user || null };
      // One place only: never leaves a stale copy of the token in the other area.
      await local.remove([KEYS.token, KEYS.expiresAt, KEYS.user]);
      if (sessionArea !== local) await sessionArea.remove([KEYS.token, KEYS.expiresAt, KEYS.user]);
      await (remember ? local : sessionArea).set(entry);
      const meta = { [KEYS.remember]: Boolean(remember) };
      if (email !== undefined) meta[KEYS.email] = email;
      await local.set(meta);
    },
    async clearSession() {
      // Only the short JWT: the device token survives a transient 401 and
      // is only removed on "Sign out" (clearDevice) or when switching servers.
      const keys = [KEYS.token, KEYS.expiresAt, KEYS.user];
      await local.remove(keys);
      if (sessionArea !== local) await sessionArea.remove(keys);
    },
    /** Trocar de servidor apaga o token do anterior: ele nunca vai ao novo. */
    async changeOrigin(origin) {
      const cur = (await local.get(KEYS.origin))[KEYS.origin];
      if (cur && cur !== origin) {
        await this.clearSession();
        await this.clearDevice(); // o segredo de um servidor nunca vai a outro
      }
      await local.set({ [KEYS.origin]: origin });
    },
  };
}
