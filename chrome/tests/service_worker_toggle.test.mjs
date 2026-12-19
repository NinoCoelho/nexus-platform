// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// The toolbar icon opens and closes the panel — including when the click WAKES the service worker
// (listener runs before storage answers) and when the worker remembers nothing.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
// SW_PATH only serves to prove the test fails the old code.
const SRC = fs.readFileSync(process.env.SW_PATH || path.join(ROOT, "service-worker.js"), "utf8");

/** fake chrome: any unlisted API becomes a harmless function; addListener stays registered. */
function loadWorker({ stored = {}, storageDelayMs = 0, panelAnswers = false }) {
  const calls = [];
  const listeners = {};
  const mk = (p, own = {}) =>
    new Proxy(function () {}, {
      get: (_t, k) => {
        if (k in own) return own[k];
        if (k === "then") return undefined;
        if (k === "addListener") return (fn) => { (listeners[p] ||= []).push(fn); };
        return mk(`${p}.${String(k)}`);
      },
      set: (_t, k, v) => { own[k] = v; return true; },
      apply: () => Promise.resolve(undefined),
    });
  const chrome = mk("chrome");
  // Fake objects that still accept any unlisted API (they become harmless functions).
  const fake = (p, obj) =>
    new Proxy(obj, { get: (t, k) => (k in t ? t[k] : k === "then" ? undefined : mk(`${p}.${String(k)}`)) });
  const rec = (name, impl) => (...a) => { calls.push([name, ...a]); return impl ? impl(...a) : Promise.resolve(); };
  chrome.storage = fake("chrome.storage", {
    session: {
      get: (key) => new Promise((r) => setTimeout(() => r(typeof key === "string" ? { [key]: stored[key] } : { ...stored }), storageDelayMs)),
      set: async (o) => { Object.assign(stored, o); },
      remove: async () => {},
    },
    local: { get: async () => ({}), set: async () => {}, remove: async () => {} },
    onChanged: { addListener() {} },
  });
  chrome.runtime = fake("chrome.runtime", {
    onStartup: { addListener() {} }, onInstalled: { addListener() {} },
    onMessage: { addListener(fn) { (listeners["msg"] ||= []).push(fn); } },
    sendMessage: async (m) => {
      if (m.type === "PANEL_PING" && panelAnswers) return { open: true };
      throw new Error("Receiving end does not exist");
    },
    getURL: (p) => p, lastError: null, getManifest: () => ({ version: "1.0.0" }),
  });
  chrome.sidePanel = fake("chrome.sidePanel", {
    setPanelBehavior: async () => {}, getOptions: async () => ({}),
    setOptions: rec("setOptions"), open: rec("open"), close: rec("close"),
    onOpened: { addListener: (fn) => { (listeners["opened"] ||= []).push(fn); } }, onClosed: { addListener() {} },
  });
  chrome.tabs = fake("chrome.tabs", {
    query: async () => [], get: async (id) => ({ id, windowId: 1 }), ungroup: rec("ungroup"),
    onCreated: { addListener() {} }, onActivated: { addListener() {} },
    onUpdated: { addListener() {} }, onRemoved: { addListener() {} },
  });
  chrome.contextMenus = fake("chrome.contextMenus", { removeAll: (cb) => cb && cb(), create() {}, onClicked: { addListener() {} } });
  chrome.action = fake("chrome.action", { onClicked: { addListener: (fn) => { (listeners["click"] ||= []).push(fn); } }, setBadgeText: async () => {}, setBadgeBackgroundColor: async () => {} });
  const sb = { chrome, importScripts() {}, console, setTimeout, clearTimeout, Promise, JSON, Object };
  sb.self = sb;
  vm.createContext(sb);
  vm.runInContext(SRC, sb);
  return {
    calls,
    click: (tab) => listeners["click"].forEach((f) => f(tab)),
    opened: (tabId) => (listeners["opened"] || []).forEach((f) => f({ tabId })),
  };
}

const settle = (ms = 400) => new Promise((r) => setTimeout(r, ms));
const TAB = { id: 7, windowId: 1 };

test("2nd click CLOSES when the panel is open — even with the worker freshly woken (slow storage)", async () => {
  const w = loadWorker({ stored: { activatedTabs: { 7: 1 } }, storageDelayMs: 80, panelAnswers: true });
  w.click(TAB); // o clique chega ANTES do storage responder
  await settle();
  assert.ok(w.calls.some((c) => c[0] === "close"), "devia fechar o painel");
});

test("closes even if the worker lost the map of activated tabs (the panel is the source of truth)", async () => {
  const w = loadWorker({ stored: {}, storageDelayMs: 0, panelAnswers: true });
  w.click(TAB);
  await settle();
  assert.ok(w.calls.some((c) => c[0] === "close"));
});

test("painel fechado: o clique ABRE", async () => {
  const w = loadWorker({ stored: { activatedTabs: { 7: 1 } }, panelAnswers: false });
  w.click(TAB);
  await settle();
  assert.ok(w.calls.some((c) => c[0] === "open"), "devia abrir");
  assert.ok(!w.calls.some((c) => c[0] === "close"));
});

test("primeiro clique numa aba nova abre e ativa", async () => {
  const w = loadWorker({ stored: {}, panelAnswers: false });
  w.click({ id: 9, windowId: 1 });
  await settle();
  assert.ok(w.calls.some((c) => c[0] === "open" && c[1].tabId === 9));
});

test("open() runs SYNCHRONOUSLY inside the click (before any await) — otherwise Chrome refuses for lack of a gesture", async () => {
  for (const panelAnswers of [false, true]) {
    const w = loadWorker({ stored: { activatedTabs: { 7: 1 } }, storageDelayMs: 80, panelAnswers });
    w.click(TAB);
    // NO await here: the call must already have happened.
    assert.ok(w.calls.some((c) => c[0] === "open" && c[1].tabId === 7), `synchronous open (panelAnswers=${panelAnswers})`);
    await settle();
  }
});

test("awake worker that knows the panel is open: closes directly, without calling open()", async () => {
  const w = loadWorker({ stored: {}, panelAnswers: true });
  await settle(50);
  w.opened(7); // sidePanel.onOpened
  await settle(50);
  w.calls.length = 0;
  w.click(TAB);
  await settle();
  assert.ok(w.calls.some((c) => c[0] === "close"));
  assert.ok(!w.calls.some((c) => c[0] === "open"));
});
