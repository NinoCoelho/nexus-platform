// Configuração remota: origem do servidor + sessão (token). O token fica em
// chrome.storage.session (some ao fechar o navegador) a menos que o usuário
// marque "manter conectado" — aí vai para storage.local. Origem e e-mail ficam
// em storage.local.

export const KEYS = {
  origin: "nxOrigin",
  email: "nxEmail",
  remember: "nxRemember",
  token: "nxToken",
  expiresAt: "nxTokenExp",
  user: "nxUser",
};

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

/**
 * Valida e normaliza a origem do servidor. https obrigatório, exceto
 * localhost/127.0.0.1 (desenvolvimento). Devolve {origin} ou {error}.
 */
export function normalizeOrigin(input) {
  let raw = String(input || "").trim();
  if (!raw) return { error: "Informe o endereço do servidor." };
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(raw)) {
    const host = raw.split(/[/:]/)[0].toLowerCase();
    raw = (LOCAL_HOSTS.has(host) ? "http://" : "https://") + raw;
  }
  let url;
  try {
    url = new URL(raw);
  } catch (_) {
    return { error: "Endereço inválido." };
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    return { error: "Use um endereço http(s)." };
  }
  if (url.username || url.password) return { error: "Não inclua usuário/senha no endereço." };
  if (url.protocol === "http:" && !LOCAL_HOSTS.has(url.hostname)) {
    return { error: "Servidores remotos precisam de https." };
  }
  return { origin: url.origin };
}

/** Padrão de host permission para a origem (sem porta: o Chrome ignora porta). */
export function originPattern(origin) {
  const u = new URL(origin);
  return `${u.protocol}//${u.hostname}/*`;
}

/** Store sobre áreas do chrome.storage (injetáveis para teste). */
export function createConfigStore({ local, session }) {
  const sessionArea = session || local;
  return {
    async load() {
      const l = await local.get([KEYS.origin, KEYS.email, KEYS.remember, KEYS.token, KEYS.expiresAt, KEYS.user]);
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
      };
    },
    async setOrigin(origin) {
      await local.set({ [KEYS.origin]: origin });
    },
    async saveSession({ token, expiresAt, user }, { email, remember }) {
      const entry = { [KEYS.token]: token, [KEYS.expiresAt]: expiresAt || "", [KEYS.user]: user || null };
      // Um lugar só: nunca deixa uma cópia antiga do token na outra área.
      await local.remove([KEYS.token, KEYS.expiresAt, KEYS.user]);
      if (sessionArea !== local) await sessionArea.remove([KEYS.token, KEYS.expiresAt, KEYS.user]);
      await (remember ? local : sessionArea).set(entry);
      const meta = { [KEYS.remember]: Boolean(remember) };
      if (email !== undefined) meta[KEYS.email] = email;
      await local.set(meta);
    },
    async clearSession() {
      const keys = [KEYS.token, KEYS.expiresAt, KEYS.user];
      await local.remove(keys);
      if (sessionArea !== local) await sessionArea.remove(keys);
    },
    /** Trocar de servidor apaga o token do anterior: ele nunca vai ao novo. */
    async changeOrigin(origin) {
      const cur = (await local.get(KEYS.origin))[KEYS.origin];
      if (cur && cur !== origin) await this.clearSession();
      await local.set({ [KEYS.origin]: origin });
    },
  };
}
