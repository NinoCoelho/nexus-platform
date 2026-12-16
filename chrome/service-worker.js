const SESSION_MAP_KEY = "tabSessions";
const ACTIVATED_KEY = "activatedTabs";
const OPEN_KEY = "openTabs";
const GROUP_TITLE = "Nexus";
const GROUP_COLOR = "purple";
const PANEL_PATH = "panel.html";

// Shared text-first perception probes (same canonical source as
// agent/src/nexus/browser/probes.py). importScripts of a bundled extension
// file is allowed in MV3; probes are never fetched at runtime.
importScripts("probes.js");

let openTabs = {};
let activatedTabs = {};

const EXT_VERSION = chrome.runtime.getManifest().version;

// ── Selo da barra de ferramentas ──────────────────────────────────────────
// O painel informa o estado (BADGE); o selo é global e sobrevive à
// suspensão do service worker (estado em storage.session).
const BADGES = {
  connected: { text: "●", color: "#2f6b3a", title: "badgeConnected" },
  disconnected: { text: "!", color: "#8a847a", title: "badgeDisconnected" },
  working: { text: "…", color: "#0f5c57", title: "badgeWorking" },
  confirm: { text: "1", color: "#c2410c", title: "badgeConfirm" },
};

// ── Idioma (menus, selo) ─────────────────────────────────────────────────
// Mesma regra do painel: idioma da conta (espelho em storage.local.nxLang,
// gravado pelo painel a partir de /auth/me; ausente = automático) › idioma do
// navegador › inglês. chrome.i18n só segue o navegador, então o texto vem de
// _locales/<dir>/messages.json lido com fetch (o service worker não importa o
// dicionário ES do painel). Mantenha swResolveLang igual a lib/i18n.js
// (o teste confere).
const SW_LOCALE_DIRS = { pt: "pt_BR", en: "en", es: "es" };

function swMatchLang(tag) {
  const primary = String(tag || "").trim().toLowerCase().split(/[-_]/)[0];
  return primary in SW_LOCALE_DIRS ? primary : null;
}

function swResolveLang(stored, browser) {
  const fromStored = swMatchLang(stored);
  if (fromStored) return fromStored;
  for (const tag of browser || []) {
    const m = swMatchLang(tag);
    if (m) return m;
  }
  return "en";
}

const swMessageCache = {};
async function swMessages(lang) {
  if (!swMessageCache[lang]) {
    try {
      const res = await fetch(chrome.runtime.getURL(`_locales/${SW_LOCALE_DIRS[lang]}/messages.json`));
      swMessageCache[lang] = await res.json();
    } catch (_) {
      swMessageCache[lang] = {};
    }
  }
  return swMessageCache[lang];
}

async function swText(key) {
  let stored = null;
  try {
    stored = (await chrome.storage.local.get("nxLang")).nxLang;
  } catch (_) {}
  const browser = [];
  try { browser.push(chrome.i18n.getUILanguage()); } catch (_) {}
  const lang = swResolveLang(stored, browser);
  const m = await swMessages(lang);
  const en = lang === "en" ? m : await swMessages("en");
  return (m[key] && m[key].message) || (en[key] && en[key].message) || key;
}

async function applyBadge(state) {
  const b = BADGES[state] || BADGES.disconnected;
  try {
    await chrome.action.setBadgeText({ text: b.text });
    await chrome.action.setBadgeBackgroundColor({ color: b.color });
    await chrome.action.setBadgeTextColor({ color: "#ffffff" });
    await chrome.action.setTitle({ title: await swText(b.title) });
  } catch (_) {}
}

async function setBadgeState(state) {
  await chrome.storage.session.set({ badgeState: state });
  await applyBadge(state);
}

// Ao subir o navegador/instalar: sem sessão guardada = desconectado.
async function initBadge() {
  const data = await chrome.storage.session.get(["badgeState", "nxToken"]);
  const local = await chrome.storage.local.get(["nxToken", "nxDevice"]);
  const has = Boolean(data.nxToken || local.nxToken || local.nxDevice);
  await setBadgeState(has ? data.badgeState || "connected" : "disconnected");
}
initBadge();
chrome.runtime.onStartup.addListener(initBadge);
chrome.runtime.onInstalled.addListener(initBadge);

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false }).catch(() => {});

// Recria os menus no idioma resolvido (instalação, início do navegador e
// troca de idioma na conta).
async function buildMenus() {
  const items = [
    ["nexus-open", "menuOpenAction", ["action"]],
    ["nexus-page", "menuOpenPage", ["page"]],
    ["nexus-selection", "menuAskSelection", ["selection"]],
    ["nexus-link", "menuAskLink", ["link"]],
  ];
  const titles = await Promise.all(items.map(([, key]) => swText(key)));
  await new Promise((resolve) => chrome.contextMenus.removeAll(resolve));
  items.forEach(([id, , contexts], i) => {
    chrome.contextMenus.create({ id, title: titles[i], contexts }, () => void chrome.runtime.lastError);
  });
}
chrome.runtime.onInstalled.addListener(buildMenus);
chrome.runtime.onStartup.addListener(buildMenus);
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local" || !changes.nxLang) return;
  buildMenus();
  chrome.storage.session.get("badgeState").then((d) => applyBadge(d.badgeState || "disconnected"));
});

async function getMap(key) {
  const data = await chrome.storage.session.get(key);
  return data[key] || {};
}

async function setMap(key, map) {
  await chrome.storage.session.set({ [key]: map });
}

async function applyPolicy(tab) {
  const want = activatedTabs[tab.id] != null;
  let opts = {};
  try {
    opts = await chrome.sidePanel.getOptions({ tabId: tab.id });
  } catch (_) {}
  if (want) {
    await chrome.sidePanel.setOptions({ tabId: tab.id, path: PANEL_PATH, enabled: true });
  } else if (opts.enabled !== false) {
    await chrome.sidePanel.setOptions({ tabId: tab.id, enabled: false });
  }
}

async function healAllTabs() {
  try {
    const tabs = await chrome.tabs.query({});
    for (const tab of tabs) {
      try {
        await applyPolicy(tab);
      } catch (_) {}
    }
  } catch (_) {}
}

// O clique no ícone ACORDA o worker e o listener roda antes do storage responder:
// sem esperar isto, activatedTabs estava vazio e o clique era tratado como "abrir".
let stateLoaded = false;
let stateReady = getMap(ACTIVATED_KEY).then((m) => {
  activatedTabs = { ...m, ...activatedTabs };
  healAllTabs();
}).catch(() => {});

// openTabs sobrevive ao sono do service worker (ele dorme ~30 s ocioso e antes
// esquecia que o painel estava aberto: o 2º clique no ícone então "abria" de novo
// em vez de fechar). Só zera ao iniciar o navegador.
stateReady = Promise.all([
  stateReady,
  getMap(OPEN_KEY).then((m) => {
    openTabs = { ...m, ...openTabs };
  }).catch(() => {}),
]).then(() => {
  stateLoaded = true;
});
chrome.runtime.onStartup.addListener(() => {
  openTabs = {};
  chrome.storage.session.remove(OPEN_KEY).catch(() => {});
});

/** O painel responde ao PANEL_PING quando está aberto NESTA aba (funciona em qualquer versão do Chrome). */
async function panelIsOpen(tab) {
  // O painel é a fonte da verdade; openTabs pode estar velho (painel fechado pelo "X" do Chrome).
  try {
    const r = await Promise.race([
      chrome.runtime.sendMessage({ type: "PANEL_PING", tabId: tab.id }),
      new Promise((resolve) => setTimeout(resolve, 300)),
    ]);
    return Boolean(r && r.open);
  } catch (_) {
    return false; // ninguém ouviu: painel fechado
  }
}

if (chrome.sidePanel.onOpened) {
  chrome.sidePanel.onOpened.addListener((info) => {
    if (info.tabId != null) {
      openTabs[info.tabId] = true;
      setMap(OPEN_KEY, openTabs).catch(() => {});
    }
  });
}

if (chrome.sidePanel.onClosed) {
  chrome.sidePanel.onClosed.addListener((info) => {
    if (info.tabId != null) {
      delete openTabs[info.tabId];
      setMap(OPEN_KEY, openTabs).catch(() => {});
    }
  });
}

async function activateTab(tab) {
  if (activatedTabs[tab.id] != null) return false;
  activatedTabs[tab.id] = tab.windowId;
  await setMap(ACTIVATED_KEY, activatedTabs);
  try {
    await chrome.sidePanel.setOptions({ tabId: tab.id, path: PANEL_PATH, enabled: true });
  } catch (_) {}
  handleGroupAdd({ tabId: tab.id }).catch(() => {});
  return true;
}

async function finishTab(tab) {
  try {
    await chrome.tabs.ungroup(tab.id);
  } catch (_) {}
  if (activatedTabs[tab.id] != null) {
    delete activatedTabs[tab.id];
    await setMap(ACTIVATED_KEY, activatedTabs);
  }
  await handleRemoveSession(tab.id);
  try {
    await chrome.sidePanel.setOptions({ tabId: tab.id, enabled: false });
  } catch (_) {}
  delete openTabs[tab.id];
  await setMap(OPEN_KEY, openTabs);
  if (chrome.sidePanel.close) {
    try {
      await chrome.sidePanel.close({ tabId: tab.id });
    } catch (_) {}
  }
}

function tryOpen(tabId) {
  chrome.sidePanel.open({ tabId }).catch((err) => {
    console.warn("[nexus] sidePanel.open failed:", err && err.message);
  });
}

// ATENÇÃO: chrome.sidePanel.open() só vale DENTRO do gesto do clique. Qualquer `await` de verdade
// antes dele (storage, mensagem ao painel) gasta o gesto e o painel simplesmente não abre.
// Por isso a função é síncrona até o open(); a decisão de FECHAR vem depois, com o que já
// foi perguntado antes (ping ao painel + estado persistido). Abrir um painel já aberto não faz nada.
function onActivateGesture(tab, { toggle = true } = {}) {
  // Worker acordado e sabendo que o painel está aberto: fecha direto, sem abrir nada.
  if (toggle && stateLoaded && openTabs[tab.id] != null) {
    closeTab(tab);
    return;
  }
  // Perguntas disparadas ANTES do open(), para não confundir o painel recém-aberto com o antigo.
  const pingP = toggle ? panelIsOpen(tab) : Promise.resolve(false);
  const storedP = toggle && !stateLoaded ? getMap(OPEN_KEY).then((m) => m[tab.id] != null).catch(() => false) : Promise.resolve(false);
  if (activatedTabs[tab.id] == null) {
    chrome.sidePanel.setOptions({ tabId: tab.id, path: PANEL_PATH, enabled: true }).catch(() => {});
  }
  tryOpen(tab.id);
  (async () => {
    const wasOpen = toggle && ((await pingP) || (await storedP));
    if (wasOpen) {
      closeTab(tab);
      return;
    }
    await stateReady;
    const fresh = await activateTab(tab);
    if (fresh && openTabs[tab.id] == null) tryOpen(tab.id);
  })().catch((err) => {
    console.warn("[nexus] activate gesture failed:", err && err.message);
  });
}

function closeTab(tab) {
  finishTab(tab).catch((err) => {
    console.warn("[nexus] finishTab failed:", err && err.message);
  });
}

function seedComposer(text) {
  chrome.storage.session
    .set({ composerSeed: text })
    .then(() => chrome.runtime.sendMessage({ type: "SEED_COMPOSER", text }))
    .catch(() => {});
}

chrome.action.onClicked.addListener((tab) => {
  onActivateGesture(tab);
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (!tab) return;
  if (info.menuItemId === "nexus-open" || info.menuItemId === "nexus-page") {
    onActivateGesture(tab, { toggle: false });
    return;
  }
  if (info.menuItemId === "nexus-selection") {
    const sel = (info.selectionText || "").trim();
    onActivateGesture(tab, { toggle: false });
    if (sel) {
      swText("seedSelection").then((label) =>
        seedComposer(`${label}\n\n> ${sel.replace(/\n/g, "\n> ")}\n\n`));
    }
    return;
  }
  if (info.menuItemId === "nexus-link") {
    const url = info.linkUrl || "";
    onActivateGesture(tab, { toggle: false });
    if (url) swText("seedLink").then((label) => seedComposer(`${label} ${url}\n\n`));
  }
});

chrome.tabs.onCreated.addListener((tab) => {
  applyPolicy(tab).catch(() => {});
});

chrome.tabs.onActivated.addListener(({ tabId }) => {
  chrome.tabs
    .get(tabId)
    .then((tab) => applyPolicy(tab))
    .catch(() => {});
});

async function handleGetState(msg) {
  const tabs = await chrome.tabs.query({ active: true, windowId: msg.windowId });
  const tab = tabs[0];
  if (!tab) throw new Error("no active tab");
  const map = await getMap(SESSION_MAP_KEY);
  const bound = map[tab.id] || {};
  // No session id is minted here. A bot has exactly one endless thread,
  // resolved server-side (GET /bots carries `session_id`; GET
  // /bots/{id}/thread resolves-or-creates). Minting one per tab is what gave
  // a single bot a sibling chat for every tab the panel was ever opened on —
  // the thing the single-thread model exists to prevent. A tab with no
  // binding yet reports null and the panel resolves the coordinator's thread.
  return {
    tabId: tab.id,
    windowId: tab.windowId,
    sessionId: bound.sessionId || null,
    projectId: bound.projectId || null,
    url: tab.url || "",
    title: tab.title || "",
  };
}

// Rebind the tab to a server-known session — a bot's thread or a team chat.
async function handleSetSession(msg) {
  const map = await getMap(SESSION_MAP_KEY);
  map[msg.tabId] = { sessionId: msg.sessionId, projectId: msg.projectId || null };
  await setMap(SESSION_MAP_KEY, map);
  return { ok: true };
}

async function handleRemoveSession(tabId) {
  const map = await getMap(SESSION_MAP_KEY);
  if (map[tabId]) {
    delete map[tabId];
    await setMap(SESSION_MAP_KEY, map);
  }
}

function extractPageText(maxChars) {
  const noise =
    "nav, header, footer, aside, script, style, noscript, svg, iframe, form, " +
    "[aria-hidden='true'], [hidden], [role='navigation'], [role='banner'], " +
    "[role='contentinfo'], [role='complementary']";
  const blocks = new Set(["P", "DIV", "LI", "H1", "H2", "H3", "H4", "H5", "H6", "TR", "BLOCKQUOTE", "PRE", "SECTION", "ARTICLE", "TD", "SPAN"]);
  let root =
    document.querySelector("article") ||
    document.querySelector("main") ||
    document.querySelector("[role='main']") ||
    document.querySelector("#content") ||
    document.body;
  if (!root || !root.innerText || !root.innerText.trim()) root = document.body;
  if (!root) return { url: location.href, title: document.title, text: "" };
  const parts = [];
  let lastBlock = "";
  let total = 0;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const p = node.parentElement;
      if (!p) return NodeFilter.FILTER_REJECT;
      const tag = p.tagName;
      if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT" || tag === "SVG" || tag === "IFRAME") {
        return NodeFilter.FILTER_REJECT;
      }
      if (p.closest(noise)) return NodeFilter.FILTER_REJECT;
      if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const val = node.nodeValue.trim();
    if (!val) continue;
    let block = node.parentElement;
    while (block && block !== root && !blocks.has(block.tagName)) block = block.parentElement;
    const btag = block ? block.tagName : "";
    if (btag && btag !== lastBlock) {
      parts.push("\n");
      lastBlock = btag;
    } else if (parts.length && total > 0) {
      parts.push(" ");
    }
    parts.push(val);
    total += val.length + 1;
    if (total > maxChars + 200) break;
  }
  let text = parts.join("").replace(/[ \t]+/g, " ").replace(/ ?\n ?/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  if (text.length > maxChars) text = text.slice(0, maxChars) + "\n…[truncated]";
  return { url: location.href, title: document.title, text };
}

function pageRead(selector, full, mode) {
  if (mode === "outline") {
    const out = [];
    for (const h of document.querySelectorAll("h1,h2,h3,h4")) {
      const t = (h.innerText || "").trim();
      if (t) out.push(`${"#".repeat(Number(h.tagName[1]))} ${t}`);
      if (out.length >= 120) break;
    }
    return { ok: true, url: location.href, title: document.title, outline: out };
  }
  if (mode === "links") {
    const seen = new Set();
    const out = [];
    for (const a of document.querySelectorAll("a[href]")) {
      const t = (a.innerText || "").trim();
      if (!t || !/^https?:/.test(a.href)) continue;
      const key = `${t}|${a.href}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(`[${t.slice(0, 80)}] ${a.href}`);
      if (out.length >= 60) break;
    }
    return { ok: true, url: location.href, title: document.title, links: out };
  }
  if (!selector) return { ok: false, error: "selector required for raw reads" };
  const root = document.querySelector(selector);
  if (!root) return { ok: false, error: `selector not found: ${selector}` };
  const cap = full ? 24000 : 8000;
  const raw = (root.innerText || "").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  const text = raw.length > cap ? raw.slice(0, cap) + "\n…[truncated]" : raw;
  return { ok: true, url: location.href, title: document.title, text };
}

function pageClick(selector, text) {
  if (!selector && !text) {
    return { ok: false, error: "click requires a CSS selector or visible text" };
  }
  let el = selector ? document.querySelector(selector) : null;
  if (!el && text) {
    // Deep text search: pierce open shadow roots (component portals).
    // Self-contained because chrome.scripting serializes this function.
    const deepQueryAll = (sel) => {
      const out = [];
      const walk = (root) => {
        out.push(...root.querySelectorAll(sel));
        for (const n of root.querySelectorAll("*")) {
          if (n.shadowRoot) walk(n.shadowRoot);
        }
      };
      walk(document);
      return out;
    };
    // Fluent-UI-style grids (M365 admin, etc.) render rows as td/tr/role'd
    // cells with no anchor — plain button/a/span matching misses them.
    const nodes = deepQueryAll(
      "button, a, input, [role='button'], summary, li, div, span, " +
        "td, th, tr, [role='row'], [role='gridcell'], [role='option'], " +
        "[role='menuitem'], [role='tab'], [role='treeitem']"
    );
    // Prefer in-viewport matches: an open flyout parks the background page
    // off-screen (negative coords) with size intact — those text matches
    // are dead. Fall back to the first off-screen match only when nothing
    // overlaps the viewport (deep scroll flows).
    const inVp = (n) => {
      const r = n.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return false;
      const vh = window.innerHeight || 0;
      const vw = window.innerWidth || 0;
      return r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw;
    };
    const climb = (n) =>
      n.closest(
        "a, button, [role='button'], [role='row'], [role='gridcell'], " +
          "[role='option'], [role='menuitem'], [role='tab'], [role='treeitem'], td, li"
      ) || n;
    let fallback = null;
    for (const n of nodes) {
      const label = (
        n.innerText ||
        n.value ||
        n.getAttribute("aria-label") ||
        n.title ||
        ""
      ).trim();
      if (label && label.includes(text)) {
        if (inVp(n)) {
          // The matched node is often an inner text span; grid/list
          // handlers live on the interactive ancestor. closest() stays
          // within the element's root (cannot cross shadow boundaries),
          // but the synthetic click still bubbles out of open roots.
          el = climb(n);
          break;
        }
        if (!fallback) fallback = n;
      }
    }
    if (!el && fallback) el = climb(fallback);
  }
  if (!el) {
    return {
      ok: false,
      error:
        `element not found (text: ${text}) — the item may be virtualized ` +
        "(rendered only while scrolled into view: scroll and retry), or " +
        "exist only as text with no click handler. Locate it first with " +
        "find_element / interactive_map, or click by CSS selector via js.",
    };
  }
  el.scrollIntoView({ block: "center" });
  el.click();
  return { ok: true, clicked: selector || text || el.tagName.toLowerCase() };
}

function pageType(selector, value, submit) {
  // Guard: no selector AND nothing focusable focused → actionable error
  // instead of "element not found: null". Contenteditable counts (chat
  // composers — Messenger, Slack web — are editable divs, not inputs).
  if (
    !selector &&
    !document.querySelector("input:focus, textarea:focus, [contenteditable]:focus")
  ) {
    return {
      ok: false,
      error:
        "type requires a selector or a focused field — click/focus the input " +
        "first (or pass the selector from find_element)",
    };
  }
  const el = document.querySelector(
    selector || "input:focus, textarea:focus, [contenteditable]:focus"
  );
  if (!el) return { ok: false, error: `element not found: ${selector}` };
  // Nunca preencher senhas, códigos de uso único nem cartões: o agente não
  // deve ver nem digitar credenciais (o usuário faz isso).
  const fieldKind = [el.type, el.getAttribute("autocomplete"), el.name, el.id].join(" ");
  if (/password|one-time-code|cc-number|cc-csc|current-password|new-password|senha|cvv|cvc/i.test(fieldKind)) {
    return { ok: false, error: "campo sensível (senha/código/cartão): peça ao usuário para preenchê-lo" };
  }
  el.focus();
  if (el.isContentEditable) {
    // Editable divs have no value property — set the text and let the
    // framework's input listener pick it up.
    el.textContent = value;
    el.dispatchEvent(new InputEvent("input", { bubbles: true, data: value, inputType: "insertText" }));
  } else {
    const desc = Object.getOwnPropertyDescriptor(el.constructor.prototype, "value");
    if (desc && desc.set) desc.set.call(el, value);
    else el.value = value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  if (submit) {
    for (const type of ["keydown", "keyup"]) {
      el.dispatchEvent(
        new KeyboardEvent(type, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true })
      );
    }
  }
  return { ok: true, typed: value.length, submitted: !!submit };
}

function pageScroll(dy) {
  window.scrollBy({ top: dy || 600 });
  return { ok: true, y: Math.round(window.scrollY) };
}

// Fill a stored site login (resolved server-side by the site_credentials
// tool; the panel only ever sees the values transiently). Mirrors the
// server-side CDP fill in nexus/cdp_fill.py.
function pageNavigate(url) {
  location.href = url;
  return { ok: true, navigating: url };
}

function pageTranscript(lang) {
  const player = document.getElementById("movie_player");
  const pr =
    (player && player.getPlayerResponse && player.getPlayerResponse()) ||
    window.ytInitialPlayerResponse;
  const tracks =
    pr && pr.captions && pr.captions.playerCaptionsTracklistRenderer &&
    pr.captions.playerCaptionsTracklistRenderer.captionTracks;
  const title = (pr && pr.videoDetails && pr.videoDetails.title) || document.title;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const pickTrack = () => {
    if (!tracks || !tracks.length) return null;
    if (lang) {
      const t = tracks.find((x) =>
        (x.languageCode || "").toLowerCase().startsWith(String(lang).toLowerCase())
      );
      if (t) return t;
    }
    return tracks[0];
  };
  const viaFetch = async () => {
    const track = pickTrack();
    if (!track) return { fail: "no caption tracks in player data" };
    let r;
    try {
      r = await fetch(track.baseUrl + "&fmt=json3", { credentials: "include" });
    } catch (e) {
      return { fail: `timedtext fetch error: ${e}` };
    }
    const body = await r.text().catch(() => "");
    if (!body) return { fail: `timedtext returned HTTP ${r.status} with empty body` };
    let data;
    try {
      data = JSON.parse(body);
    } catch (e) {
      return { fail: `timedtext returned non-JSON (HTTP ${r.status})` };
    }
    const lines = (data.events || [])
      .map((e) => (e.segs || []).map((s) => s.utf8).join(""))
      .filter(Boolean);
    if (!lines.length) return { fail: "json3 response had no events" };
    return { lang: track.languageCode || "", via: "fetch", text: lines.join("\n") };
  };
  const viaDom = async () => {
    const exp =
      document.querySelector("#description-inline-expander #expand") ||
      document.querySelector("#expand");
    if (exp) {
      try {
        exp.click();
        await wait(300);
      } catch (e) {}
    }
    let clicked = false;
    for (let i = 0; i < 20; i++) {
      const segs = document.querySelectorAll("ytd-transcript-segment-renderer .segment-text");
      if (segs.length) {
        const lines = Array.from(segs)
          .map((s) => (s.textContent || "").trim())
          .filter(Boolean);
        if (lines.length) return { lang: "", via: "dom", text: lines.join("\n") };
      }
      if (!clicked) {
        const btn = document.querySelector(
          "ytd-video-description-transcript-section-renderer button"
        );
        if (btn) {
          try {
            btn.click();
            clicked = true;
          } catch (e) {}
        }
      }
      await wait(500);
    }
    return { fail: "transcript panel did not open" };
  };
  return (async () => {
    const a = await viaFetch();
    if (a.text) return a;
    const b = await viaDom();
    if (b.text) return b;
    return { fail: `${a.fail}; ${b.fail}` };
  })().then((res) => {
    if (!res.text) return { ok: false, error: res.fail };
    const text = res.text.length > 60000 ? res.text.slice(0, 60000) + "\n…[truncated]" : res.text;
    return { ok: true, url: location.href, title, lang: res.lang || "", via: res.via, text };
  });
}

const PAGE_ACTIONS = {
  read: { func: pageRead, args: ["selector", "full", "mode"] },
  click: { func: pageClick, args: ["selector", "text"] },
  type: { func: pageType, args: ["selector", "value", "submit"] },
  scroll: { func: pageScroll, args: ["dy"] },
};

// Actions implemented by the shared probe library (same source as CDP).
// Invoked via chrome.scripting.executeScript with the self-contained
// __nexus_probes function (importScripts'd above). Closure-free by design
// so executeScript function serialization preserves behavior.
const PROBE_ACTIONS = new Set([
  "find_element",
  "inspect_element",
  "viewport_info",
  "page_signature",
  "interactive_map",
]);

const PROBE_ARGS = {
  find_element: (p) => ({
    role: p.role,
    text: p.text,
    tag: p.tag,
    aria_label: p.aria_label,
    visible: p.visible,
    limit: p.limit,
  }),
  inspect_element: (p) => ({ selector: p.selector }),
  viewport_info: () => ({}),
  page_signature: () => ({}),
  interactive_map: (p) => ({ limit: p.limit }),
};

// Chrome revokes the activeTab grant on cross-origin navigations — SSO
// flows (Microsoft/Google login bouncing between origins) silently drop
// it, and every injection then fails with cryptic internal errors.
// Recognize them and tell the agent how to recover.
function friendlyInjectError(err) {
  const raw = String(err && err.message ? err.message : err);
  if (/cannot access contents|has not been invoked|cannot access a chrome|no host permission|permission/i.test(raw)) {
    return (
      raw +
      " [no scripting access to this tab — the activeTab grant was lost " +
      "(cross-origin navigations revoke it, e.g. SSO logins). Ask the user " +
      "to either click the Nexus icon on the tab again, or use the panel's " +
      "'Grant page access' button (persists across navigations), then retry.]"
    );
  }
  return raw;
}

async function runProbe(tabId, name, params) {
  try {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: self.__nexus_probes,
      args: [name, (PROBE_ARGS[name] || (() => ({})))((params || {}))],
    });
    return res && res.result ? res.result : { ok: false, error: "no result" };
  } catch (err) {
    return { ok: false, error: friendlyInjectError(err) };
  }
}

const readCache = new Map();
const READ_TTL_MS = 15000;

function invalidateReadCache(tabId) {
  const prefix = `${tabId}|`;
  for (const key of readCache.keys()) {
    if (key.startsWith(prefix)) readCache.delete(key);
  }
}

async function resolveTargetTabId(msg) {
  if (!msg.tab) return msg.tabId;
  const base = await chrome.tabs.get(msg.tabId);
  const info = await groupInfo(base);
  const needle = String(msg.tab).toLowerCase();
  const candidates = info.others;
  const match =
    candidates.find((t) => (t.url || "").toLowerCase().includes(needle)) ||
    candidates.find((t) => (t.title || "").toLowerCase().includes(needle));
  if (!match) {
    const known = candidates.map((t) => t.title || t.url).join("; ");
    throw new Error(`no grouped tab matches "${msg.tab}"${known ? ` (grouped: ${known})` : " (group is empty)"}`);
  }
  return match.tabId;
}

// Actions whose effect the agent otherwise can't see without a re-read:
// diff the page signature before/after (same contract as the CDP surface's
// _verified — url_changed/state_changed/dialogs/page_signature).
const VERIFY_ACTIONS = new Set(["click", "type", "scroll"]);

// Settle-poll: clicks/types often kick off async SPA navigation, so the
// immediate post-signature can be mid-flight. Poll until it stops moving
// (≤1s) — same policy as the CDP surface.
async function withVerificationDiff(tabId, before, result) {
  let after = await runProbe(tabId, "page_signature", {});
  const deadline = Date.now() + 1000;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 150));
    const latest = await runProbe(tabId, "page_signature", {});
    if (JSON.stringify(latest) === JSON.stringify(after)) break;
    after = latest;
  }
  return {
    ...result,
    url_changed: Boolean(before && before.ok !== false && before.url !== after.url),
    state_changed: Boolean(
      before && before.ok !== false && before.textHash !== after.textHash
    ),
    dialogs: (after && after.dialogs) || [],
    page_signature: after,
  };
}

async function handlePageAct(msg) {
  const params = msg.params || {};
  const tabId = await resolveTargetTabId(msg);
  if (msg.action === "navigate") {
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        world: "MAIN",
        func: pageNavigate,
        args: [params.url || ""],
      });
    } catch (_) {}
    return { ok: true, navigating: params.url };
  }
  if (msg.action === "screenshot") {
    // Visible-tab screenshot (viewport). Degrades with a clear error when
    // the tab isn't capturable (e.g. no activeTab / <all_urls> grant).
    // captureVisibleTab takes a WINDOW id and returns the data-url string
    // directly — passing a tabId (as it once did) yields "No window with
    // id: <tabId>" and an undefined screenshot.
    try {
      const t = await chrome.tabs.get(tabId);
      const dataUrl = await chrome.tabs.captureVisibleTab(t.windowId, {
        format: "jpeg",
        quality: 60,
      });
      return {
        ok: true,
        screenshot: dataUrl,
        url: t.url || "",
        title: t.title || "",
      };
    } catch (err) {
      return { ok: false, error: friendlyInjectError(err) };
    }
  }
  if (msg.action === "js" || msg.action === "fill_login") {
    // Sem eval e sem senhas: o painel já recusa; defesa em profundidade.
    return { ok: false, error: "ação não suportada pela extensão" };
  }
  if (msg.action === "transcript") {
    try {
      const [res] = await chrome.scripting.executeScript({
        target: { tabId },
        world: "MAIN",
        func: pageTranscript,
        args: [params.lang || ""],
      });
      return res && res.result ? res.result : { ok: false, error: "no result" };
    } catch (err) {
      return { ok: false, error: String(err) };
    }
  }
  if (PROBE_ACTIONS.has(msg.action)) {
    return runProbe(tabId, msg.action, params);
  }
  // Default read (text mode, no selector) uses the shared readPage probe
  // so CDP and the extension return an identical perception contract.
  if (msg.action === "read" && !params.selector && (!params.mode || params.mode === "text")) {
    try {
      const [res] = await chrome.scripting.executeScript({
        target: { tabId },
        func: self.__nexus_probes,
        args: [
          "readPage",
          // Parity with the CDP surface (8000) — the page tool used to
          // return 12k/40k chars, and per-turn tool budgets (15k tokens)
          // were routinely blown by 2-3 extension reads alone.
          { maxChars: params.full ? 24000 : 8000, maxLinks: 80, maxFields: 40 },
        ],
      });
      return res && res.result ? res.result : { ok: false, error: "extraction failed" };
    } catch (err) {
      return { ok: false, error: friendlyInjectError(err) };
    }
  }
  const spec = PAGE_ACTIONS[msg.action];
  if (!spec) return { ok: false, error: `unknown action: ${msg.action}` };
  const verify = VERIFY_ACTIONS.has(msg.action);
  const before = verify ? await runProbe(tabId, "page_signature", {}) : null;
  try {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: spec.func,
      args: spec.args.map((k) => (params[k] === undefined ? null : params[k])),
    });
    const result = res && res.result ? res.result : { ok: false, error: "no result" };
    if (verify && result.ok !== false) {
      return await withVerificationDiff(tabId, before, result);
    }
    return result;
  } catch (err) {
    return { ok: false, error: friendlyInjectError(err) };
  }
}

async function extractTab(tabId, maxChars) {
  let url = "";
  try {
    const t = await chrome.tabs.get(tabId);
    url = t.url || "";
  } catch (_) {
    return null;
  }
  const key = `${tabId}|${url}|${maxChars}`;
  const hit = readCache.get(key);
  if (hit && Date.now() - hit.at < READ_TTL_MS) return hit.val;
  try {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: extractPageText,
      args: [maxChars],
    });
    if (res && res.result) {
      readCache.set(key, { at: Date.now(), val: res.result });
      return res.result;
    }
  } catch (err) {
    console.warn("[nexus] extractTab failed:", err && err.message);
  }
  return null;
}

async function findNexusGroup(windowId) {
  const groups = await chrome.tabGroups.query({ windowId });
  return groups.find((g) => g.title === GROUP_TITLE) || null;
}

async function groupInfo(tab) {
  const group = await findNexusGroup(tab.windowId);
  const others = group
    ? (await chrome.tabs.query({ windowId: tab.windowId, groupId: group.id }))
        .filter((t) => t.id !== tab.id)
        .map((t) => ({ tabId: t.id, url: t.url || "", title: t.title || "" }))
    : [];
  return { inGroup: !!group && tab.groupId === group.id, others, groupId: group ? group.id : -1 };
}

async function handleGroupInfo(msg) {
  const tab = await chrome.tabs.get(msg.tabId);
  const info = await groupInfo(tab);
  return { ok: true, ...info };
}

// Origin of the resolved target tab (current tab, or a grouped tab when
// msg.tab is set) — the panel uses it for per-site auto-allow of js/navigate.
async function handleTargetOrigin(msg) {
  const tabId = await resolveTargetTabId(msg);
  const tab = await chrome.tabs.get(tabId);
  let origin = "";
  let host = "";
  try {
    const u = new URL(tab.url || "");
    origin = u.origin;
    host = u.host;
  } catch (_) {}
  return { ok: true, origin, host, url: tab.url || "" };
}

async function handleGroupAdd(msg) {
  const tab = await chrome.tabs.get(msg.tabId);
  const existing = await findNexusGroup(tab.windowId);
  if (existing && tab.groupId === existing.id) {
    return { ok: true, groupId: existing.id };
  }
  let groupId;
  if (existing) {
    groupId = await chrome.tabs.group({ tabIds: [tab.id], groupId: existing.id });
  } else {
    groupId = await chrome.tabs.group({ tabIds: [tab.id], createProperties: { windowId: tab.windowId } });
    await chrome.tabGroups.update(groupId, { title: GROUP_TITLE, color: GROUP_COLOR });
  }
  return { ok: true, groupId };
}

async function handleExtractContext(msg) {
  const tab = await chrome.tabs.get(msg.tabId);
  const page = (await extractTab(msg.tabId, msg.maxChars || 800)) || {
    url: tab.url || "",
    title: tab.title || "",
    text: null,
  };
  const info = await groupInfo(tab);
  const group = info.others.slice(0, 8).map((t) => ({ url: t.url, title: t.title }));
  return { ok: true, page, group, inGroup: info.inGroup, groupCount: info.others.length };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    try {
      if (msg.type === "GET_STATE") {
        sendResponse(await handleGetState(msg));
      } else if (msg.type === "EXTRACT_CONTEXT") {
        sendResponse(await handleExtractContext(msg));
      } else if (msg.type === "GROUP_INFO") {
        sendResponse(await handleGroupInfo(msg));
      } else if (msg.type === "TARGET_ORIGIN") {
        sendResponse(await handleTargetOrigin(msg));
      } else if (msg.type === "GROUP_ADD") {
        sendResponse(await handleGroupAdd(msg));
      } else if (msg.type === "PAGE_ACT") {
        sendResponse(await handlePageAct(msg));
      } else if (msg.type === "SET_SESSION") {
        sendResponse(await handleSetSession(msg));
      } else if (msg.type === "BADGE") {
        await setBadgeState(String(msg.state || ""));
        sendResponse({ ok: true });
      } else {
        sendResponse({ error: "unknown message type" });
      }
    } catch (err) {
      sendResponse({ error: String(err && err.message ? err.message : err) });
    }
  })();
  return true;
});

function broadcast(payload) {
  chrome.runtime.sendMessage(payload).catch(() => {});
}

chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.url || change.title || change.status === "complete") {
    invalidateReadCache(tabId);
    broadcast({ type: "TAB_UPDATED", tabId, windowId: tab.windowId, url: tab.url || "", title: tab.title || "" });
  }
});

chrome.tabs.onRemoved.addListener((tabId, removeInfo) => {
  (async () => {
    await handleRemoveSession(tabId);
    if (activatedTabs[tabId] != null) {
      delete activatedTabs[tabId];
      await setMap(ACTIVATED_KEY, activatedTabs);
    }
    delete openTabs[tabId];
    await setMap(OPEN_KEY, openTabs);
    broadcast({ type: "TAB_REMOVED", tabId, windowId: removeInfo.windowId });
  })().catch(() => {});
});
