// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { Eraser, Pencil } from "lucide-react";
import { api, sseStream } from "../api";
import { isStandalone } from "../edition";
import { Button } from "../components/Button";
import { ConfirmDialog, Dialog } from "../components/ui";
import { loadChatModel, AUTO_CHAT_MODEL } from "../components/ModelPicker";
import {
  CHAT_MODE_KEY, applyRoleDefaults, loadMode, loadModelByMode, parseMode, saveModelChoice, sendMode,
  type ChatMode, type ModelByMode, type ModelSlot, type RoleDefaults,
} from "../components/chat/modes";
import { latestPlan } from "../components/chat/planModel";
import { PlanActionsContext } from "../components/chat/PlanCard";
import { VaultLinkProvider } from "../components/chat/VaultLink";
import { BotFormDialog, type BotForm } from "../components/chat/BotFormDialog";
import { BotSwitcher } from "../components/chat/BotSwitcher";
import { Composer } from "../components/chat/Composer";
import { TeamChips } from "../components/bots/TeamChips";
import { duplicateBot } from "../components/bots/botsApi";
import { GrantChip } from "../components/chat/GrantChip";
import { HitlDialog } from "../components/chat/HitlDialog";
import { PausedBanner } from "../components/chat/PausedBanner";
import { Thread } from "../components/chat/Thread";
import { MASTER_BOT, type BotItem } from "../components/chat/bots";
import { useAttachments } from "../components/chat/useAttachments";
import {
  fetchSatelliteDownload, type SatelliteDownload,
} from "../components/settings/satelliteApi";
import { SatellitePairDialog } from "../components/settings/SatellitePairDialog";
import { loadReasoning, saveReasoning, type ReasoningChoice } from "../apiRouting";
import { useChatStream } from "../components/chat/useChatStream";
import { useGlobalEvents } from "../hooks/useGlobalEvents";
import { setOpenChat } from "../components/collab/openChat";
import { useNotifications } from "../components/notifications/NotificationsProvider";
import { errorMessage, useT } from "../i18n";
import { useConfirm } from "../hooks/useConfirm";

/** localStorage, or null when the browser blocks access to it. */
function browserStorage(): Storage | null {
  try { return localStorage; } catch { return null; /* Storage bloqueado */ }
}

export default function Chat({
  openSessionId,
  onConsumedOpenSession,
  unreadByBot,
  onOpenInVault,
}: {
  /** Session to open (Sessions screen → "Open in chat"); null when nothing is pending. */
  openSessionId?: string | null;
  /** Tells App the id was consumed — lets the same session be reopened later. */
  onConsumedOpenSession?: () => void;
  /** Unread notices per bot id. */
  unreadByBot?: Record<string, number>;
  /** Note popup → "Open in Vault" (effective path, already resolved). */
  onOpenInVault?: (path: string) => void;
}) {
  const { t: tr } = useT();
  const { peekSession } = useNotifications();
  const [bots, setBots] = useState<BotItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  // Composer model: "auto" delegates to the gateway router; explicit name
  // goes in the send payload (and the proxy error comes back as a chat banner).
  // Modo (auto/plan) e um modelo por modo; sem a chave nova, os dois
  // nascem do valor antigo de `nxp-chat-model`.
  const [mode, setModeState] = useState<ChatMode>(loadMode);
  const [modelByMode, setModelByMode] = useState<ModelByMode>(() => {
    const store = browserStorage();
    return loadModelByMode(store, loadChatModel());
  });
  const chatModel = modelByMode[mode];
  const [reasoning, setReasoning] = useState<ReasoningChoice>(loadReasoning);
  const [pageError, setPageError] = useState("");
  const [search, setSearch] = useState("");
  const [contextMatches, setContextMatches] = useState<Record<string, string>>({});
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<BotItem | null>(null);
  const [deleting, setDeleting] = useState<BotItem | null>(null);
  const [menuBot, setMenuBot] = useState<{ bot: BotItem; top: number; left: number } | null>(null);
  const [fwdMsg, setFwdMsg] = useState<{ content: string } | null>(null);
  const [botMenuOpen, setBotMenuOpen] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  // bots with a turn in progress (sessions), fed by the global
  const [workingSids, setWorkingSids] = useState<Set<string>>(new Set());
  // §14.1 — satellite onboarding card ('connect my computer')
  const [satellite, setSatellite] = useState<{ eligible: boolean; connected: boolean } | null>(null);
  const [satDismissed, setSatDismissed] = useState(() => {
    if (isStandalone()) return true; // the satellite is built in: nothing to connect
    try {
      return localStorage.getItem("nxp-sat-banner-dismissed") === "1";
    } catch {
      return false;
    }
  });
  function dismissSatBanner() {
    setSatDismissed(true);
    try {
      localStorage.setItem("nxp-sat-banner-dismissed", "1");
    } catch {
      /* Storage blocked — only valid for this session */
    }
  }
  const [satPairOpen, setSatPairOpen] = useState(false);
  const [satDownload, setSatDownload] = useState<SatelliteDownload | null>(null);
  // transient confirmation when the computer connects while the card was open
  const [satJustConnected, setSatJustConnected] = useState(false);
  const satWasOffline = useRef(false);
  const [notice, setNotice] = useState("");
  const [teamInfo, setTeamInfo] = useState<{ name: string } | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const att = useAttachments();

  const botsView = bots.map((b) => ({ ...b, working: workingSids.has(b.session_id) }));
  const selected = botsView.find((b) => b.id === selectedId) ?? null;
  const selectedRef = useRef<BotItem | null>(null);
  selectedRef.current = selected;
  const botsRef = useRef<BotItem[]>([]);
  botsRef.current = bots;

  // ---- bootstrap: the UI Master IS the COORDINATOR (main) — always present,
  // no auto-create (the "+ New bot" is for additional bots) ------------------
  const loadBots = useCallback(async (): Promise<BotItem[]> => {
    const list = await api<BotItem[]>("GET", "/api/bots");
    const arr = (Array.isArray(list) ? list : []).map((b) => ({
      ...b,
      lastMessage: b.last_message ?? b.lastMessage ?? "",
    }));
    // backfill: only when the persona is empty (core default); a persona
    // edited by the user is never overwritten
    const master = arr.find((b) => b.id === "main");
    if (master && !(master.persona ?? "").trim()) {
      try {
        await api("PATCH", "/api/config", { coordinator: { persona: MASTER_BOT.persona } });
        master.persona = MASTER_BOT.persona;
      } catch { /* keep the current persona */ }
    }
    setBots(arr);
    return arr;
  }, []);

  const chat = useChatStream({
    // open session → adopt its mode; no session → localStorage default
    onSessionMode: (m) => setModeState(m === null ? loadMode() : parseMode(m)),
    // fresh snippet + session_id in the sidebar (the session may have just been created)
    onSettled: async ({ sid, snippet }) => {
      try {
        const arr = await loadBots();
        const sel = selectedRef.current;
        if (!sel) return;
        setBots(arr.map((b) =>
          b.id === sel.id ? { ...b, session_id: sid ?? b.session_id, lastMessage: snippet || b.lastMessage } : b,
        ));
      } catch { /* the list refreshes on the next cycle */ }
    },
  });
  const { sid, messages, busy, thinking } = chat;
  const error = pageError || chat.error;
  const flashNotice = (msg: string, ms = 3500) => { setNotice(msg); setTimeout(() => setNotice(""), ms); };

  useEffect(() => {
    let alive = true;
    async function pollSatellite() {
      try {
        const data = await api<{ eligible: boolean; connected: boolean }>("GET", "/api/satellite/onboarding");
        if (alive) setSatellite(data);
      } catch {
        /* no session yet — the card does not even show */
      }
    }
    void pollSatellite();
    const t = setInterval(pollSatellite, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const satShowCard = !!satellite?.eligible && !satellite.connected && !satDismissed;
  useEffect(() => {
    if (!satShowCard || satDownload) return;
    fetchSatelliteDownload().then(setSatDownload).catch(() => { /* sem link: o card segue sem ele */ });
  }, [satShowCard, satDownload]);
  useEffect(() => {
    if (!satellite?.eligible) return;
    if (!satellite.connected) { satWasOffline.current = true; return; }
    if (!satWasOffline.current) return;
    satWasOffline.current = false;
    setSatPairOpen(false);
    setSatJustConnected(true);
    const t = setTimeout(() => setSatJustConnected(false), 6000);
    return () => clearTimeout(t);
  }, [satellite]);

  useEffect(() => {
    if (!selectedId) return;
    try {
      localStorage.setItem("nxp-chat-selected-bot", selectedId);
    } catch {
      /* Storage bloqueado */
    }
  }, [selectedId]);

  useEffect(() => {
    (async () => {
      try {
        const arr = await loadBots();
        if (arr.length) {
          let saved: string | null = null;
          try {
            saved = localStorage.getItem("nxp-chat-selected-bot");
          } catch {
            /* Storage bloqueado */
          }
          const pick = arr.find((b) => b.id === saved)?.id ?? arr[0].id;
          setSelectedId((cur) => cur ?? pick);
        }
      } catch (e) {
        setPageError(errorMessage(e));
      }
    })();
  }, [loadBots]);

  // ---- thread do bot selecionado (mono chat) -------------------------------
  // Pending "Open in chat" override: the specific session to open when
  // the selection change happens (instead of the bot's current thread).
  const threadOverrideRef = useRef<string | null>(null);
  const { load, resetThread } = chat;

  // Looking at a conversation reads its notices.
  useEffect(() => {
    setOpenChat(sid ?? null);
    return () => setOpenChat(null);
  }, [sid]);

  useEffect(() => {
    if (!selectedId) { resetThread(); return; }
    // Consumed here to open THIS session instead of the bot's current thread.
    const override = threadOverrideRef.current;
    threadOverrideRef.current = null;
    void load(selectedId, override ?? undefined);
  }, [selectedId, load, resetThread]);

  // ---- "Open in chat" (Sessions screen) -----------------------------------
  // Resolves the session owner from what is already in memory (bots carry
  // the current thread's session_id). With no match, the session itself names the owner
  // (project_id = bot) and opens the requested transcript — even if it is not the
  // bot's current thread. With no resolvable owner, warns and gives up: with no bot selected
  // sending is already blocked, and inventing parallel state is not worth it.
  const consumedOpenRef = useRef<string | null>(null);

  useEffect(() => {
    if (!openSessionId) { consumedOpenRef.current = null; return; }
    if (consumedOpenRef.current === openSessionId) return;
    if (bots.length === 0) return; // espera o bootstrap carregar os bots
    consumedOpenRef.current = openSessionId;
    const owner = bots.find((b) => b.session_id === openSessionId);
    if (owner) {
      // common case: it is the bot's current thread — selecting it already opens correctly
      // (when the bot is already selected but showing another session, load its thread).
      if (owner.id === selectedId && sid !== openSessionId) void load(owner.id);
      setSelectedId(owner.id);
      onConsumedOpenSession?.();
      return;
    }
    void (async () => {
      try {
        const detail = await api<{ project_id?: string | null }>("GET", `/api/sessions/${openSessionId}`);
        const ownerBot = detail.project_id ? bots.find((b) => b.id === detail.project_id) : undefined;
        if (ownerBot) {
          // thread arquivado/antigo do bot — o override faz a troca de
          // selection loads THIS session instead of the current thread
          threadOverrideRef.current = openSessionId;
          setSelectedId(ownerBot.id);
        } else {
          // automatic session (kanban/workflow/scheduler): no bot to chat with —
          // show its HITL + read-only conversation in a popup instead
          peekSession(openSessionId);
        }
      } catch (e) {
        setPageError(errorMessage(e));
      }
      onConsumedOpenSession?.();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSessionId, bots]);

  // Scrolling: only follows the end while the user is at the end. Scrolling up
  // (reading the reasoning, old messages) releases the follow and shows the
  // "jump to end" shortcut; sending a message or switching conversation re-sticks.
  const stickRef = useRef(true);
  const [showJump, setShowJump] = useState(false);
  const NEAR_BOTTOM = 80;

  const onThreadScroll = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM;
    stickRef.current = near;
    setShowJump(!near);
  }, []);

  const jumpToEnd = useCallback(() => {
    stickRef.current = true;
    setShowJump(false);
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, []);

  useEffect(() => {
    stickRef.current = true;
    setShowJump(false);
  }, [selectedId, sid]);

  useEffect(() => {
    if (messages[messages.length - 1]?.role === "user") stickRef.current = true;
    if (!stickRef.current) return;
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages, thinking]);

  // ---- bots trabalhando ----------------------------------------------------
  // Single snapshot (GET /turn/active) only for still-unknown sessions; after
  // that the global channel's turn_started/turn_settled events keep the state.
  // loadBots() runs on every completed turn — without this filter it would become
  // one request per bot each time.
  const snapshotted = useRef(new Set<string>());
  const botSessions = bots.map((b) => b.session_id).filter(Boolean).join("|");
  useEffect(() => {
    const fresh = botSessions.split("|").filter((s) => s && !snapshotted.current.has(s));
    if (!fresh.length) return;
    fresh.forEach((s) => snapshotted.current.add(s));
    void Promise.all(fresh.map(async (s) => {
      try {
        const r = await api<{ running?: boolean }>("GET", `/api/chat/${s}/turn/active`);
        return r.running ? s : null;
      } catch {
        snapshotted.current.delete(s); // retry on the next cycle
        return null;
      }
    })).then((running) => {
      const add = running.filter((s): s is string => !!s);
      if (add.length) setWorkingSids((prev) => new Set([...prev, ...add]));
    });
  }, [botSessions]);

  useGlobalEvents((e) => {
    if (e.kind === "chat_message" && e.sessionId) {
      if (e.sessionId === sid) void chat.refresh();
      void loadBots().catch(() => { /* the list refreshes on the next cycle */ });
    }
    if (!e.sessionId || (e.kind !== "turn_started" && e.kind !== "turn_settled")) return;
    const s = e.sessionId;
    snapshotted.current.add(s);
    setWorkingSids((prev) => {
      const next = new Set(prev);
      if (e.kind === "turn_started") next.add(s); else next.delete(s);
      return next;
    });
  });

  // ---- composer actions -----------------------------------------------------
  function changeModelFor(forMode: ModelSlot, m: string) {
    setModelByMode((cur) => ({ ...cur, [forMode]: m }));
    const store = browserStorage();
    saveModelChoice(store, forMode, m); // this mode only: inherited defaults of the others do not freeze
  }
  const changeChatModel = (m: string) => changeModelFor(mode, m);

  // Gateway defaults (plan/execute) for whoever has not chosen anything in that mode yet.
  function applyModelDefaults(d: RoleDefaults) {
    const store = browserStorage();
    setModelByMode((cur) => applyRoleDefaults(store, cur, d));
  }

  function changeMode(m: ChatMode) {
    setModeState(m);
    // The mode follows the session: write it straight to it (the next send also carries the mode).
    if (sid) void api("PUT", `/api/sessions/${sid}/mode`, { mode: m }).catch(() => {});
    try {
      localStorage.setItem(CHAT_MODE_KEY, m);
    } catch {
      /* Storage full/blocked — stays in memory only */
    }
  }

  function changeReasoning(r: ReasoningChoice) {
    setReasoning(r);
    saveReasoning(r);
  }

  const sendArgs = (extra: { attachments: import("../components/chat/chatUtils").MsgAttachment[] }) => {
    const m = sendMode(mode, planStatus(), busy);
    return turnArgs(m, extra);
  };
  // Execute turn uses the `execute` slot model; the others use the current mode's.
  const turnArgs = (m: string, extra: { attachments: import("../components/chat/chatUtils").MsgAttachment[] }) => ({
    botId: selected?.id ?? "",
    model: ((m === "execute" ? modelByMode.execute : chatModel) !== AUTO_CHAT_MODEL
      ? (m === "execute" ? modelByMode.execute : chatModel) : ""),
    mode: m,
    reasoning,
    restoreInput: setInput,
    ...extra,
  });

  function onSend(text: string, attachments: import("../components/chat/chatUtils").MsgAttachment[]) {
    if (!selected) return;
    // attachments only go in new turns (the engine rejects them in the queue)
    if (busy && attachments.length) { chat.setError(tr("chat.err.attachBusy")); return; }
    setPageError("");
    void chat.send({ ...sendArgs({ attachments }), text });
  }

  // Status of the conversation's latest plan (null if there is no plan).
  function planStatus(): string | null {
    for (let i = messages.length - 1; i >= 0; i--) {
      const p = latestPlan(messages[i].tools ?? []) ?? messages[i].planResult;
      if (p) return p.plan.status;
    }
    return null;
  }

  // Approves the plan and fires ONE turn with mode=execute (per-turn flag, not
  // persisted; the user's toggle does not change).
  async function approvePlan(path: string) {
    await api("POST", "/api/plans/approve-plan", { path });
    void chat.send({ ...turnArgs("execute", { attachments: [] }), text: tr("chat.plan.executeMsg") });
  }

  // Resumes a plan that stopped midway (approved/executing) with a new execute turn.
  async function resumePlan(path: string) {
    await api("POST", "/api/plans/approve-plan", { path });
    void chat.send({ ...turnArgs("execute", { attachments: [] }), text: tr("chat.plan.resumeMsg") });
  }

  function latestPlanKey(): string | null {
    for (let i = messages.length - 1; i >= 0; i--) {
      const p = latestPlan(messages[i].tools ?? []) ?? messages[i].planResult;
      if (p) return JSON.stringify(p.plan);
    }
    return null;
  }

  async function cancelPlan(path: string) {
    if (!(await confirm({ title: tr("chat.plan.cancel"), message: tr("chat.plan.cancelConfirm"), confirmLabel: tr("chat.plan.cancel") }))) return;
    await api("POST", "/api/plans/cancel-plan", { path });
  }

  function resend() {
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    void chat.resendFailed(sendArgs({ attachments: [] }), lastUser?.content.trim() ?? "");
  }

  async function forwardTo(botId: string) {
    const t = bots.find((b) => b.id === botId);
    const content = fwdMsg?.content ?? "";
    if (!t || !fwdMsg) return;
    setFwdMsg(null);
    try {
      let tSid = t.session_id || "";
      if (!tSid) {
        const d = await api<{ session_id?: string }>("GET", `/api/bots/${t.id}/thread`);
        tSid = d.session_id ?? "";
      }
      void (async () => {
        try {
          for await (const _ of sseStream("POST", "/api/chat/stream", {
            message: content,
            surface: "web",
            project_id: t.id,
            ...(tSid ? { session_id: tSid } : {}),
          })) {
            /* drena o turno em background */
          }
          flashNotice(tr("chat.page.forwarded", { name: t.name }));
          void loadBots();
        } catch {
          setPageError(tr("chat.page.forwardFailed", { name: t.name }));
        }
      })();
    } catch (e) {
      setPageError(errorMessage(e));
    }
  }

  /** Clear context: only runs after confirmation (dialog). */
  const [confirm, confirmEl] = useConfirm();
  async function undoTurn() {
    if (!(await confirm({ title: tr("chat.msg.undo"), message: tr("chat.msg.undoConfirm"), confirmLabel: tr("chat.msg.undo") }))) return;
    await chat.undoLastTurn();
  }
  async function rewind(seq: number | undefined, content: string) {
    if (!(await confirm({ title: tr("chat.thread.rewind"), message: tr("chat.thread.rewindConfirm"), confirmLabel: tr("chat.thread.rewind") }))) return;
    await chat.rewindTo(seq, content, setInput);
  }

  async function clearContext() {
    const newSid = await chat.clearContext();
    setConfirmClear(false);
    if (newSid) {
      setBots((prev) => prev.map((b) => (b.id === selectedId ? { ...b, session_id: newSid, lastMessage: "" } : b)));
    }
  }

  // ---- CRUD de bots ----------------------------------------------------------
  async function saveBot(form: BotForm) {
    if (!editing) return;
    setPageError("");
    try {
      if (editing.id === "main") {
        // coordinator: persona vive no config do motor (patch parcial)
        await api("PATCH", "/api/config", { coordinator: { persona: form.persona, name: form.name } });
      } else {
        await api("PATCH", `/api/bots/${editing.id}`, {
          name: form.name, persona: form.persona, icon: form.icon, color: form.color,
          description: form.description, model: form.model,
        });
      }
      setEditing(null);
      await loadBots();
    } catch (e) {
      setPageError(errorMessage(e));
    }
  }

  async function deleteBot() {
    if (!deleting) return;
    setPageError("");
    try {
      await api("DELETE", `/api/bots/${deleting.id}?chats=archive`);
      const wasSelected = deleting.id === selectedId;
      setDeleting(null);
      await loadBots();
      if (wasSelected) {
        setSelectedId(bots.find((b) => b.id !== deleting.id)?.id ?? null);
        chat.resetThread();
      }
    } catch (e) {
      setPageError(errorMessage(e));
    }
  }

  async function createBot(form: BotForm) {
    if (!form.name.trim()) return;
    setPageError("");
    try {
      const created = await api<BotItem>("POST", "/api/bots", {
        name: form.name.trim(), persona: form.persona.trim(), icon: form.icon, color: form.color,
        description: form.description, model: form.model,
      });
      setCreating(false);
      const arr = (await loadBots()) ?? [];
      const merged: BotItem = { ...created, lastMessage: created.last_message ?? created.lastMessage ?? "" };
      if (!arr.some((b) => b.id === merged.id)) arr.push(merged);
      setBots([...arr]);
      setSelectedId(merged.id);
    } catch (e) {
      setPageError(errorMessage(e));
    }
  }

  async function copyBot(b: BotItem) {
    setPageError("");
    try {
      const created = await duplicateBot(b);
      await loadBots();
      setSelectedId(created.id);
    } catch (e) {
      setPageError(errorMessage(e));
    }
  }

  // opens a team chat: team session + leader bot
  function openTeam(sessionId: string, leadId: string) {
    if (!leadId) return;
    if (leadId === selectedId) { void load(leadId, sessionId); return; }
    threadOverrideRef.current = sessionId;
    setSelectedId(leadId);
  }

  // text search over CONTEXTS: session FTS filters bots with content
  // correspondente ao termo (session_id do resultado → bot dono do thread)
  useEffect(() => {
    const term = search.trim();
    if (!term) { setContextMatches({}); return; }
    const t = setTimeout(async () => {
      try {
        const data = await api<{ results: { session_id: string; snippet?: string }[] }>(
          "GET", `/api/sessions/search?q=${encodeURIComponent(term)}&limit=50`,
        );
        const matches: Record<string, string> = {};
        for (const r of data.results ?? []) {
          if (r.session_id && !(r.session_id in matches)) matches[r.session_id] = r.snippet ?? "";
        }
        setContextMatches(matches);
      } catch {
        setContextMatches({});
      }
    }, 250);
    return () => clearTimeout(t);
  }, [search]);

  const term = search.trim().toLowerCase();
  const filtered = botsView.filter((b) => {
    if (!term) return true;
    return (
      b.name.toLowerCase().includes(term) ||
      b.persona.toLowerCase().includes(term) ||
      b.session_id in contextMatches
    );
  });

  return (
    <VaultLinkProvider value={{ sessionId: sid, onOpenInVault }}>
    <PlanActionsContext.Provider value={{ approve: approvePlan, cancel: cancelPlan, resume: resumePlan, busy, latestPlanKey: latestPlanKey() }}>
    <div className="chat-wrap">
      <div className="chat-main">
        {satJustConnected && (
          <div className="banner" role="status">
            <strong>{tr("chat.sat.connected")}</strong> {tr("chat.sat.connectedBody")}
          </div>
        )}
        {satShowCard && (
          <div className="banner" style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <span style={{ flex: 1, minWidth: 260 }}>
              <strong>{tr("chat.sat.connectTitle")}</strong> {tr("chat.sat.connectBody")}
              <span className="muted" style={{ display: "block", fontSize: 11, marginTop: 2 }}>
                {tr("chat.sat.state")} <strong>{tr("chat.sat.notConnected")}</strong>
                {satDownload?.min_app_version && ` · ${tr("chat.sat.minVersion", { v: satDownload.min_app_version })}`}
                {satDownload?.available && satDownload.version && ` · ${tr("chat.sat.latest", { v: satDownload.version })}`}
              </span>
            </span>
            <Button variant="primary" size="compact" onClick={() => setSatPairOpen(true)}>
              {tr("chat.sat.connect")}
            </Button>
            <button className="icon-btn" title={tr("chat.sat.dismiss")} onClick={dismissSatBanner}>
              ×
            </button>
          </div>
        )}
        <SatellitePairDialog open={satPairOpen} onClose={() => setSatPairOpen(false)} />
        {chat.quotaHit && <div className="banner">{chat.quotaHit}</div>}
        {chat.retrying && (
          <div className="banner">
            {chat.retrying}
            <button className="banner-btn" onClick={chat.cancelRetry}>{tr("chat.page.cancel")}</button>
          </div>
        )}
        {chat.paused && !busy && <PausedBanner paused={chat.paused} onResume={() => void chat.resumePaused()} />}
        {error && <div className="banner">{error}</div>}
        {(notice || chat.notice) && <div className="notice-chip">{notice || chat.notice}</div>}
        {selected && (
          <div className="bot-header">
            <BotSwitcher
              unread={unreadByBot}
              bots={botsView}
              filtered={filtered}
              selected={selected}
              working={busy || thinking}
              open={botMenuOpen}
              setOpen={setBotMenuOpen}
              search={search}
              setSearch={setSearch}
              contextMatches={contextMatches}
              onSelect={setSelectedId}
              onMenu={(bot, rect) => setMenuBot({ bot, top: rect.bottom + 4, left: rect.right - 190 })}
              onNew={() => setCreating(true)}
              onDuplicate={(b) => void copyBot(b)}
              onOpenTeam={openTeam}
              teamName={teamInfo?.name ?? null}
            />
            <span className="bot-header-actions">
              <button
                className="icon-btn"
                title={tr("chat.page.editBot")}
                aria-label={tr("chat.page.editBot")}
                onClick={() => setEditing({ ...selected })}
              >
                <Pencil size={15} />
              </button>
              <button
                className="icon-btn"
                title={busy ? tr("chat.page.clearWait") : tr("chat.page.clearTitle")}
                aria-label={tr("chat.page.clear")}
                onClick={() => setConfirmClear(true)}
                disabled={!sid || busy || messages.length === 0}
              >
                <Eraser size={16} />
              </button>
            </span>
          </div>
        )}
        {sid && <TeamChips sessionId={sid} bots={botsView} refreshKey={messages.length} onTeam={setTeamInfo} />}
        <Thread
          ref={scroller}
          bot={selected}
          sid={sid}
          messages={messages}
          marks={chat.marks}
          busy={busy}
          thinking={thinking}
          onRewind={(seq, content) => void rewind(seq, content)}
          onResend={resend}
          onUndo={() => void undoTurn()}
          onRetryWith={(o) => void chat.retryWith(o)}
          onForward={(content) => setFwdMsg({ content })}
          onDropFiles={att.add}
          showJump={showJump}
          onJump={jumpToEnd}
          onScroll={onThreadScroll}
        />
        <GrantChip until={chat.hitl.grantUntil} onRevoke={() => void chat.hitl.revokeGrant()} />
        <HitlDialog
          request={chat.hitl.current}
          minimized={chat.hitl.minimized}
          busy={chat.hitl.answering}
          onMinimize={chat.hitl.setMinimized}
          onAnswer={(a) => void chat.hitl.answer(a)}
          onCancel={() => void chat.hitl.cancel()}
        />
        <Composer
          bot={selected}
          bots={botsView}
          input={input}
          setInput={setInput}
          att={att}
          busy={busy}
          stopping={chat.stopping}
          sid={sid}
          ctx={chat.ctx}
          compactedAt={chat.compactedAt}
          chatModel={chatModel}
          onModel={changeChatModel}
          executeModel={modelByMode.execute}
          onExecuteModel={(m) => changeModelFor("execute", m)}
          onModelDefaults={applyModelDefaults}
          mode={mode}
          onMode={changeMode}
          reasoning={reasoning}
          onReasoning={changeReasoning}
          queued={chat.queued}
          runningMode={chat.runningMode}
          onRemoveQueued={(qid) => void chat.removeQueued(qid)}
          onSend={onSend}
          onStop={chat.stop}
        />
      </div>

      {/* menu de contexto do bot */}
      {menuBot && (
        <>
          <div style={{ position: "fixed", inset: 0, zIndex: 60 }} onMouseDown={() => setMenuBot(null)} />
          <div
            className="menu"
            style={{ position: "fixed", top: menuBot.top, left: Math.max(8, menuBot.left), zIndex: 61 }}
          >
            <button
              className="menu-item"
              onClick={() => {
                setEditing({ ...menuBot.bot });
                setMenuBot(null);
              }}
            >
              {tr("chat.page.edit")}
            </button>
            <div className="menu-sep" />
            {menuBot.bot.id !== "main" && (
              <button
                className="menu-item danger"
                onClick={() => {
                  setDeleting(menuBot.bot);
                  setMenuBot(null);
                }}
              >
                {tr("chat.page.delete")}
              </button>
            )}
          </div>
        </>
      )}

      <BotFormDialog
        open={creating || editing !== null}
        bot={editing}
        onClose={() => { setCreating(false); setEditing(null); }}
        onSubmit={(f) => (editing ? void saveBot(f) : void createBot(f))}
      />

      {confirmEl}
      <Dialog open={fwdMsg !== null} title={tr("chat.page.forwardTitle")} onClose={() => setFwdMsg(null)}>
        <div className="fwd-list">
          {bots
            .filter((b) => b.id !== selectedId)
            .map((b) => (
              <button key={b.id} className="fwd-item" onClick={() => void forwardTo(b.id)}>
                <span
                  className="fwd-avatar"
                  style={{ background: `${b.color || "#6d4acb"}1f`, color: b.color || "#6d4acb" }}
                >
                  {b.name.slice(0, 1).toUpperCase()}
                </span>
                <span>
                  <strong>{b.name}</strong>
                  <small>@{b.handle}</small>
                </span>
              </button>
            ))}
        </div>
      </Dialog>
      <Dialog
        open={confirmClear}
        title={tr("chat.page.clearQ")}
        // while archiving (LLM summary) the dialog stays open with progress
        dismissible={!chat.clearing}
        onClose={() => { if (!chat.clearing) setConfirmClear(false); }}
        actions={
          <>
            <Button variant="ghost" disabled={chat.clearing} onClick={() => setConfirmClear(false)}>
              {tr("chat.page.cancel")}
            </Button>
            <Button variant="primary" disabled={chat.clearing} onClick={() => void clearContext()}>
              {chat.clearing ? tr("chat.page.archiving") : tr("chat.page.clear")}
            </Button>
          </>
        }
      >
        {chat.clearing ? (
          <div className="clearing-progress" role="status" aria-live="polite">
            <span className="clearing-spinner" aria-hidden />
            <div>
              <strong>{tr("chat.page.summarizing")}</strong>
              <p>{tr("chat.page.summarizingBody")}</p>
              <small><ElapsedSeconds /></small>
            </div>
          </div>
        ) : (
          <p style={{ margin: 0 }}>
            {tr("chat.page.clearBody")}
          </p>
        )}
      </Dialog>
      <ConfirmDialog
        open={deleting !== null}
        title={tr("chat.page.deleteQ", { name: deleting?.name ?? "" })}
        message={tr("chat.page.deleteBody")}
        confirmLabel={tr("chat.page.deleteBot")}
        destructive
        onConfirm={() => void deleteBot()}
        onClose={() => setDeleting(null)}
      />
    </div>
    </PlanActionsContext.Provider>
    </VaultLinkProvider>
  );
}

/** Seconds counter since mount — feedback that the operation is still alive. */
function ElapsedSeconds() {
  const { t } = useT();
  const [n, setN] = useState(0);
  useEffect(() => {
    const iv = setInterval(() => setN((x) => x + 1), 1000);
    return () => clearInterval(iv);
  }, []);
  return <>{t("chat.page.elapsed", { n })}</>;
}
