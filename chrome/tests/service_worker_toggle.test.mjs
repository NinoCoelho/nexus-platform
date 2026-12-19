// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// O ícone da barra abre e fecha o painel — inclusive quando o clique ACORDA o service worker
// (listener roda antes do storage responder) e quando o worker não lembra de nada.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
// SW_PATH só serve para provar que o teste reprova o código antigo.
const SRC = fs.readFileSync(process.env.SW_PATH || path.join(ROOT, "service-worker.js"), "utf8");

/** chrome falso: qualquer API não listada vira função inócua; addListener fica registrado. */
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
  // Objetos falsos que ainda aceitam qualquer API não listada (viram funções inócuas).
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

test("2º clique FECHA quando o painel está aberto — mesmo com o worker recém-acordado (storage lento)", async () => {
  const w = loadWorker({ stored: { activatedTabs: { 7: 1 } }, storageDelayMs: 80, panelAnswers: true });
  w.click(TAB); // o clique chega ANTES do storage responder
  await settle();
  assert.ok(w.calls.some((c) => c[0] === "close"), "devia fechar o painel");
});

test("fecha mesmo que o worker tenha perdido o mapa de abas ativadas (o painel é a fonte da verdade)", async () => {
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

test("o open() roda SÍNCRONO dentro do clique (antes de qualquer await) — senão o Chrome recusa por falta de gesto", async () => {
  for (const panelAnswers of [false, true]) {
    const w = loadWorker({ stored: { activatedTabs: { 7: 1 } }, storageDelayMs: 80, panelAnswers });
    w.click(TAB);
    // NADA de await aqui: a chamada já tem de ter acontecido.
    assert.ok(w.calls.some((c) => c[0] === "open" && c[1].tabId === 7), `open síncrono (panelAnswers=${panelAnswers})`);
    await settle();
  }
});

test("worker acordado que sabe do painel aberto: fecha direto, sem chamar open()", async () => {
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
