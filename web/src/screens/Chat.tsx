// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { Eraser, Pencil } from "lucide-react";
import { api, sseStream } from "../api";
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
import { errorMessage, useT } from "../i18n";

export default function Chat({
  openSessionId,
  onConsumedOpenSession,
  onOpenInVault,
}: {
  /** Sessão a abrir (tela de Sessões → "Abrir no chat"); null quando nada pendente. */
  openSessionId?: string | null;
  /** Avisa o App que o id foi consumido — permite reabrir a mesma sessão depois. */
  onConsumedOpenSession?: () => void;
  /** Popup de nota → "Abrir no Vault" (caminho efetivo, já resolvido). */
  onOpenInVault?: (path: string) => void;
}) {
  const { t: tr } = useT();
  const [bots, setBots] = useState<BotItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  // Modelo do composer: "auto" delega ao roteador do gateway; nome explícito
  // vai no payload do envio (e o erro do proxy volta como banner do chat).
  // Modo (auto/plan) e um modelo por modo; sem a chave nova, os dois
  // nascem do valor antigo de `nxp-chat-model`.
  const [mode, setModeState] = useState<ChatMode>(loadMode);
  const [modelByMode, setModelByMode] = useState<ModelByMode>(() => {
    let store: Storage | null = null;
    try { store = localStorage; } catch { /* Storage bloqueado */ }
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
  // bots com turno em andamento (sessões), alimentado pelo canal global
  const [workingSids, setWorkingSids] = useState<Set<string>>(new Set());
  // §14.1 — card de onboarding do satélite ('conectar meu computador')
  const [satellite, setSatellite] = useState<{ eligible: boolean; connected: boolean } | null>(null);
  const [satDismissed, setSatDismissed] = useState(() => {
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
      /* Storage bloqueado — vale só nesta sessão */
    }
  }
  const [satPairOpen, setSatPairOpen] = useState(false);
  const [satDownload, setSatDownload] = useState<SatelliteDownload | null>(null);
  // confirmação passageira quando o computador conecta enquanto o card estava aberto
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

  // ---- bootstrap: o Master da UI É o COORDINATOR (main) — sempre presente,
  // sem auto-create (o "+ Novo bot" é para bots adicionais) ------------------
  const loadBots = useCallback(async (): Promise<BotItem[]> => {
    const list = await api<BotItem[]>("GET", "/api/bots");
    const arr = (Array.isArray(list) ? list : []).map((b) => ({
      ...b,
      lastMessage: b.last_message ?? b.lastMessage ?? "",
    }));
    // backfill: só quando a persona está vazia (padrão do core); uma persona
    // editada pelo usuário nunca é sobrescrita
    const master = arr.find((b) => b.id === "main");
    if (master && !(master.persona ?? "").trim()) {
      try {
        await api("PATCH", "/api/config", { coordinator: { persona: MASTER_BOT.persona } });
        master.persona = MASTER_BOT.persona;
      } catch { /* segue com a persona atual */ }
    }
    setBots(arr);
    return arr;
  }, []);

  const chat = useChatStream({
    // sessão aberta → adota o modo dela; sem sessão → padrão do localStorage
    onSessionMode: (m) => setModeState(m === null ? loadMode() : parseMode(m)),
    // snippet + session_id frescos na sidebar (a sessão pode ter nascido agora)
    onSettled: async ({ sid, snippet }) => {
      try {
        const arr = await loadBots();
        const sel = selectedRef.current;
        if (!sel) return;
        setBots(arr.map((b) =>
          b.id === sel.id ? { ...b, session_id: sid ?? b.session_id, lastMessage: snippet || b.lastMessage } : b,
        ));
      } catch { /* a lista se atualiza no próximo ciclo */ }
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
        /* sem sessão ainda — o card nem aparece */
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
  // Override pendente do "Abrir no chat": a sessão específica a abrir quando
  // a troca de seleção acontecer (em vez do thread atual do bot).
  const threadOverrideRef = useRef<string | null>(null);
  const { load, resetThread } = chat;

  useEffect(() => {
    if (!selectedId) { resetThread(); return; }
    // Consumido aqui para abrir ESTA sessão em vez do thread atual do bot.
    const override = threadOverrideRef.current;
    threadOverrideRef.current = null;
    void load(selectedId, override ?? undefined);
  }, [selectedId, load, resetThread]);

  // ---- "Abrir no chat" (tela de Sessões) -----------------------------------
  // Resolve o dono da sessão com o que já está em memória (bots carregam
  // session_id do thread atual). Sem match, a própria sessão diz o dono
  // (project_id = bot) e abre o transcript pedido — mesmo não sendo o thread
  // atual do bot. Sem dono resolvível, avisa e desiste: sem bot selecionado
  // o envio já fica bloqueado, e não vale inventar estado paralelo.
  const consumedOpenRef = useRef<string | null>(null);

  useEffect(() => {
    if (!openSessionId || consumedOpenRef.current === openSessionId) return;
    if (bots.length === 0) return; // espera o bootstrap carregar os bots
    consumedOpenRef.current = openSessionId;
    const owner = bots.find((b) => b.session_id === openSessionId);
    if (owner) {
      // caso comum: é o thread atual do bot — selecioná-lo já abre certo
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
          // seleção carregar ESTA sessão em vez do thread atual
          threadOverrideRef.current = openSessionId;
          setSelectedId(ownerBot.id);
        } else {
          flashNotice(tr("chat.page.sessionNoBot"));
        }
      } catch (e) {
        setPageError(errorMessage(e));
      }
      onConsumedOpenSession?.();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSessionId, bots]);

  // Rolagem: só acompanha o fim enquanto o usuário está no fim. Rolar para cima
  // (ler o raciocínio, mensagens antigas) solta o acompanhamento e mostra o
  // atalho "ir ao final"; enviar uma mensagem ou trocar de conversa volta a colar.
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
  // Retrato único (GET /turn/active) só das sessões ainda desconhecidas; depois
  // disso os eventos turn_started/turn_settled do canal global mantêm o estado.
  // loadBots() roda a cada turno concluído — sem este filtro viraria uma
  // requisição por bot a cada vez.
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
        snapshotted.current.delete(s); // tenta de novo no próximo ciclo
        return null;
      }
    })).then((running) => {
      const add = running.filter((s): s is string => !!s);
      if (add.length) setWorkingSids((prev) => new Set([...prev, ...add]));
    });
  }, [botSessions]);

  useGlobalEvents((e) => {
    if (!e.sessionId || (e.kind !== "turn_started" && e.kind !== "turn_settled")) return;
    const s = e.sessionId;
    snapshotted.current.add(s);
    setWorkingSids((prev) => {
      const next = new Set(prev);
      if (e.kind === "turn_started") next.add(s); else next.delete(s);
      return next;
    });
  });

  // ---- ações do composer -----------------------------------------------------
  function changeModelFor(forMode: ModelSlot, m: string) {
    setModelByMode((cur) => ({ ...cur, [forMode]: m }));
    let store: Storage | null = null;
    try { store = localStorage; } catch { /* Storage bloqueado */ }
    saveModelChoice(store, forMode, m); // só este modo: os padrões herdados dos outros não congelam
  }
  const changeChatModel = (m: string) => changeModelFor(mode, m);

  // Padrões do gateway (plano/execução) para quem ainda não escolheu nada nesse modo.
  function applyModelDefaults(d: RoleDefaults) {
    let store: Storage | null = null;
    try { store = localStorage; } catch { /* Storage bloqueado */ }
    setModelByMode((cur) => applyRoleDefaults(store, cur, d));
  }

  function changeMode(m: ChatMode) {
    setModeState(m);
    // O modo segue a sessão: grava direto nela (o próximo envio também leva o modo).
    if (sid) void api("PUT", `/api/sessions/${sid}/mode`, { mode: m }).catch(() => {});
    try {
      localStorage.setItem(CHAT_MODE_KEY, m);
    } catch {
      /* Storage cheio/bloqueado — segue só em memória */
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
  // Turno de execução usa o modelo do slot `execute`; os demais, o do modo atual.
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
    // anexos só entram em turno novo (o motor recusa na fila)
    if (busy && attachments.length) { chat.setError(tr("chat.err.attachBusy")); return; }
    setPageError("");
    void chat.send({ ...sendArgs({ attachments }), text });
  }

  // Status do plano mais recente da conversa (null se não há plano).
  function planStatus(): string | null {
    for (let i = messages.length - 1; i >= 0; i--) {
      const p = latestPlan(messages[i].tools ?? []);
      if (p) return p.plan.status;
    }
    return null;
  }

  // Aprova o plano e dispara UM turno com mode=execute (flag por turno, não
  // persistida; o toggle do usuário não muda).
  async function approvePlan(path: string) {
    await api("POST", "/api/plans/approve-plan", { path });
    void chat.send({ ...turnArgs("execute", { attachments: [] }), text: tr("chat.plan.executeMsg") });
  }

  // Retoma um plano que parou no meio (approved/executing) com um novo turno execute.
  async function resumePlan(path: string) {
    await api("POST", "/api/plans/approve-plan", { path });
    void chat.send({ ...turnArgs("execute", { attachments: [] }), text: tr("chat.plan.resumeMsg") });
  }

  function latestPlanKey(): string | null {
    for (let i = messages.length - 1; i >= 0; i--) {
      const p = latestPlan(messages[i].tools ?? []);
      if (p) return JSON.stringify(p.plan);
    }
    return null;
  }

  async function cancelPlan(path: string) {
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

  /** Limpar contexto: só roda depois da confirmação (diálogo). */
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

  // abre o chat de um time: sessão do time + bot líder
  function openTeam(sessionId: string, leadId: string) {
    if (!leadId) return;
    if (leadId === selectedId) { void load(leadId, sessionId); return; }
    threadOverrideRef.current = sessionId;
    setSelectedId(leadId);
  }

  // busca textual nos CONTEXTOS: FTS das sessões filtra bots com conteúdo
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
          onRewind={(seq, content) => void chat.rewindTo(seq, content, setInput)}
          onResend={resend}
          onUndo={() => void chat.undoLastTurn()}
          onRetryWith={(o) => void chat.retryWith(o)}
          onForward={(content) => setFwdMsg({ content })}
          onDropFiles={att.add}
          showJump={showJump}
          onJump={jumpToEnd}
          onScroll={onThreadScroll}
        />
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
        // enquanto arquiva (resumo via LLM) o diálogo fica aberto com progresso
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

/** Contador de segundos desde a montagem — feedback de que a operação segue viva. */
function ElapsedSeconds() {
  const { t } = useT();
  const [n, setN] = useState(0);
  useEffect(() => {
    const iv = setInterval(() => setN((x) => x + 1), 1000);
    return () => clearInterval(iv);
  }, []);
  return <>{t("chat.page.elapsed", { n })}</>;
}
