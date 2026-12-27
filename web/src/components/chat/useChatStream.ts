// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { errorMessage, frameErrorMessage, t as tr } from "../../i18n";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, sseStream, ApiError } from "../../api";
import { subscribeSse } from "../apps/http";
import { buildChatBody } from "./chatBody";
import { describeSendModelError } from "../../apiModels";
import { parseRouting, retryErrorMessage, type RetryOptions } from "../../apiRouting";
import { toast } from "../ui";
import type { ContextSnapshot } from "./ContextRing";
import {
  type Msg, type MsgAttachment, type QueuedItem, type ThreadMark, type BotRef,
  toSnapshot, partialStamp,
} from "./chatUtils";
import { applyFreshPlan, latestPlan, parsePlanResult, type PlanResult } from "./planModel";
import { historyToMsgs, historyToThread, type HistoryRow } from "./history";
import {
  appendDelta, appendReasoning, applyToolEvent, dropEmptyAssistant, setBot, setMsgHint, settleTools,
} from "./streamEvents";
import { applyToolProgress } from "./toolProgress";
import { applyBotDialog, type BotDialogEvent } from "./consult";
import { useHitl } from "./useHitl";

/** History with tools (timeline on reload). The window counts messages and
 * `tool` rows count too, so it is larger than the server default (200). */
const HISTORY_QS = "include_tools=1&limit=600";

type Frame = { event?: string; data: string };
type OpenStream = (signal: AbortSignal) => AsyncIterable<Frame>;

/** Mutable state of ONE turn (the stream loop does not live in React state). */
type Turn = {
  /** Text sent — returned to the composer if the user cancels the retry. */
  text: string;
  sid: string | null;
  explicitModel?: string;
  /** Mode the turn started with (absent on reattach/resume). */
  mode?: string;
  /** Reattached to a turn already in progress (no optimistic bubbles). */
  attached?: boolean;
  cancelRequested: boolean;
  stopRequested: boolean;
  /** retry-with: the user's utterance redone (replaced in `retry_of`). */
  retryUser?: Msg;
};

export type SendArgs = {
  text: string;
  botId: string;
  /** Explicit model ("" = automatic). */
  model: string;
  /** Chat mode; "auto" (or absent) = current behavior, not sent. */
  mode?: string;
  /** Composer reasoning ("auto"/absent = not sent). */
  reasoning?: string;
  attachments: MsgAttachment[];
  restoreInput: (text: string) => void;
};

export type Paused = { retryAt: number; reason?: string };

const API = "/api/chat";

/** Planos que ainda podem ter avançado no servidor (estado "vivo"). */
const PLAN_LIVE_STATUSES = ["draft", "approved", "executing"];

/** Último plano exibido na thread — mesma precedência de `applyFreshPlan`
 * (step `plan` em `tools`, depois do `planResult` do fallback do done). */
function lastThreadPlan(msgs: Msg[]): PlanResult | null {
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i];
    if (m.role !== "assistant") continue;
    const r = latestPlan(m.tools ?? []) ?? m.planResult ?? null;
    if (r) return r;
  }
  return null;
}

/**
 * Chat state and stream loop: history, turn in progress (POST
 * /chat/stream), reattach to a running turn (/turn/stream), message
 * queue, HITL requests and thread milestones. The screen only renders.
 */
export function useChatStream(opts: {
  onSettled: (info: { sid: string | null; snippet: string }) => void;
  /** Stored mode of the open session (`null` = new session/no mode: use the default). */
  onSessionMode?: (mode: string | null) => void;
}) {
  const [sid, setSidState] = useState<string | null>(null);
  // Session whose /events channel may open: only after history is applied, so
  // a `turn_started` does not reattach and have its deltas wiped by setMessages.
  const [eventsSid, setEventsSid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [busy, setBusyState] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState("");
  const [quotaHit, setQuotaHit] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [ctx, setCtx] = useState<ContextSnapshot | null>(null);
  const [compactedAt, setCompactedAt] = useState<Date | null>(null);
  const [marks, setMarks] = useState<ThreadMark[]>([]);
  const [queued, setQueued] = useState<QueuedItem[]>([]);
  const [paused, setPaused] = useState<Paused | null>(null);
  const [clearing, setClearing] = useState(false);

  const sidRef = useRef<string | null>(null);
  const busyRef = useRef(false);
  const botIdRef = useRef<string>("");
  const abortRef = useRef<AbortController | null>(null);
  const runRef = useRef(0); // token do turno atual — o mais novo manda
  const loadRef = useRef(0); // token da carga de thread atual
  const messagesLenRef = useRef(0);
  messagesLenRef.current = messages.length;
  const messagesRef = useRef<Msg[]>([]);
  messagesRef.current = messages;
  const stopRef = useRef<(() => Promise<void>) | null>(null);
  const cancelRetryRef = useRef<(() => Promise<void>) | null>(null);
  const sessionModeRef = useRef(opts.onSessionMode);
  sessionModeRef.current = opts.onSessionMode;
  /** Mode of the turn in progress (to label queued messages that run in another mode). */
  const [runningMode, setRunningMode] = useState<string | undefined>(undefined);
  const settledRef = useRef(opts.onSettled);
  settledRef.current = opts.onSettled;
  const restoreRef = useRef<((t: string) => void) | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Mensagens digitadas antes do `session` do 1º turno chegar (sem sid p/ enfileirar). */
  const pendingEnqRef = useRef<{ text: string; botId: string; mode?: string }[]>([]);
  const flushEnqRef = useRef<() => void>(() => {});
  /** `user_injected` qids already applied (channel replay does not duplicate the bubble). */
  const injectedRef = useRef(new Set<string>());

  const setSid = useCallback((v: string | null) => {
    sidRef.current = v; setSidState(v); setEventsSid(v);
  }, []);
  const setBusy = useCallback((v: boolean) => { busyRef.current = v; setBusyState(v); }, []);
  const flash = useCallback((msg: string, ms = 3500) => {
    setNotice(msg);
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    noticeTimer.current = setTimeout(() => setNotice(""), ms);
  }, []);

  // ---- contexto / marcos ------------------------------------------------
  const refreshContext = useCallback(async (s: string | null) => {
    if (!s) return;
    try {
      const u = await api<{
        estimated_context_tokens?: number; context_window_tokens?: number;
        context_pct?: number; context_zone?: string;
      }>("GET", `/api/sessions/${s}/usage`);
      const snap = toSnapshot(u.estimated_context_tokens, u.context_window_tokens, u.context_pct, u.context_zone);
      if (snap) setCtx(snap);
    } catch { /* the ring disappears silently — never blocks the chat */ }
  }, []);

  const noteCompaction = useCallback((detail: { messages_before?: number; messages_after?: number }) => {
    const n = Math.max(0, Number(detail.messages_before ?? 0) - Number(detail.messages_after ?? 0));
    setCompactedAt(new Date());
    setMarks((prev) => [...prev, {
      at: messagesLenRef.current,
      kind: "compacted",
      text: n
        ? tr("chat.mark.compacted", { n })
        : tr("chat.mark.compactedNoCount"),
    }]);
  }, []);

  // ---- stream loop ---------------------------------------------------
  /** Aplica um frame do turno. Devolve "end" quando o turno encerrou de vez. */
  const handleFrame = useCallback((kind: string | undefined, obj: Record<string, unknown>, t: Turn): "end" | void => {
    switch (kind) {
      case "session":
        if (typeof obj.session_id === "string") {
          t.sid = obj.session_id; setSid(obj.session_id);
          flushEnqRef.current();
        }
        return;
      case "routing_hint":
        setMessages((p) => setMsgHint(p, { tier: obj.tier as string | null, domain: obj.domain as string | null }));
        return;
      case "thinking":
        setThinking(true);
        if (typeof obj.text === "string" && obj.text) setMessages((p) => appendReasoning(p, obj.text as string));
        return;
      case "context": {
        const snap = toSnapshot(
          obj.estimated_context_tokens as number | undefined,
          obj.context_window_tokens as number | undefined,
          (obj.pct ?? obj.context_pct) as number | undefined,
          (obj.zone ?? obj.context_zone) as string | undefined,
        );
        if (snap) setCtx(snap);
        return;
      }
      case "compacted":
        noteCompaction(obj as Record<string, number>);
        return;
      case "reconnecting":
        if (String(obj.reason ?? "").startsWith("context_rescue")) noteCompaction({});
        return;
      case "paused_for_cooldown": {
        const at = Date.parse(String(obj.retry_after ?? ""));
        const eta = Number(obj.estimated_seconds ?? 60) * 1000;
        setPaused({ retryAt: Number.isFinite(at) ? at : Date.now() + eta, reason: String(obj.reason ?? "") });
        return;
      }
      case "retry_of":
        // The server already removed the last exchange: drop it and redo the user's utterance.
        if (t.retryUser) {
          const user = t.retryUser;
          setMessages((p) => {
            const copy = [...p];
            while (copy.length && copy[copy.length - 1].role !== "user") copy.pop();
            if (copy.length) copy.pop();
            return [...copy, user, { role: "assistant", content: "" }];
          });
        }
        return;
      case "turn_bot":
        setMessages((p) => setBot(p, (obj.bot as BotRef | null) ?? null));
        return;
      case "retry":
        // O modelo terminou sem escrever nada; o backend tenta de novo. O
        // cancelar desfaz o turno (rollback) e devolve o texto ao composer.
        if (typeof obj.session_id === "string" && obj.session_id) t.sid = obj.session_id;
        setThinking(false);
        setRetrying(tr("chat.err.retrying"));
        cancelRetryRef.current = async () => {
          t.cancelRequested = true;
          cancelRetryRef.current = null;
          setRetrying(null);
          try { await api("POST", `${API}/${t.sid}/cancel?rollback=true`); } catch { /* already finished */ }
          setMessages((prev) => (
            prev.length >= 2 &&
            prev[prev.length - 2].role === "user" &&
            prev[prev.length - 2].content === t.text &&
            prev[prev.length - 1].role === "assistant" &&
            !prev[prev.length - 1].content
          ) ? prev.slice(0, -2) : prev);
          restoreRef.current?.(t.text);
        };
        return;
      case "tool":
        setRetrying(null);
        setThinking(false);
        setMessages((p) => applyToolEvent(p, obj));
        return;
      case "tool_progress":
        setMessages((p) => applyToolProgress(p, obj));
        return;
      case "delta":
        if (typeof obj.text === "string" && obj.text) {
          setRetrying(null);
          setThinking(false);
          setMessages((p) => appendDelta(p, obj.text as string));
        }
        return;
      case "error": {
        setRetrying(null);
        if (JSON.stringify(obj).includes("quota_exceeded")) {
          setQuotaHit(tr("err.quota"));
        }
        if (obj.reason === "cancelled" && t.cancelRequested) {
          // Stopping keeps what was already answered; only the empty bubble goes away.
          if (t.stopRequested) setMessages(dropEmptyAssistant);
          return;
        }
        setError(frameErrorMessage(obj));
        setMessages(dropEmptyAssistant);
        return;
      }
      case "done": {
        setRetrying(null);
        setThinking(false);
        const reply = obj.reply as string | undefined;
        const routing = parseRouting(obj.routing);
        const plan = parsePlanResult(obj.plan_result);
        setMessages((p) => {
          const last = p[p.length - 1];
          let filled = reply && last?.role === "assistant" && !last.content
            ? [...p.slice(0, -1), { ...last, content: reply }]
            : p;
          const tail = filled[filled.length - 1];
          if (routing && tail?.role === "assistant") filled = [...filled.slice(0, -1), { ...tail, routing }];
          // Fallback: o done traz o plano ativo quando nenhum tool step o
          // entregou — plano já vindo por steps nunca é sobrescrito.
          const t = filled[filled.length - 1];
          if (plan && t?.role === "assistant" && !t.planResult && !latestPlan(t.tools ?? [])) {
            filled = [...filled.slice(0, -1), { ...t, planResult: plan }];
          }
          return settleTools(filled);
        });
        if (typeof obj.session_id === "string" && obj.session_id) { t.sid = obj.session_id; setSid(obj.session_id); }
        return; // the turn may chain another — only `turn_settled` ends it
      }
      case "turn_settled":
        return "end";
    }
  }, [noteCompaction, setSid]);

  /** Runs a turn from start to finish and updates state when done. */
  const runTurn = useCallback(async (open: OpenStream, t: Turn) => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const mine = ++runRef.current;
    const current = () => runRef.current === mine;

    setRunningMode(t.mode);
    setBusy(true);
    setQuotaHit(null);
    setError("");
    setPaused(null);
    t.sid = t.sid ?? sidRef.current;
    stopRef.current = async () => {
      if (!sidRef.current || t.stopRequested) return;
      t.stopRequested = true;
      t.cancelRequested = true;
      setStopping(true);
      try { await api("POST", `${API}/${sidRef.current}/cancel`); } catch { /* already finished */ }
    };
    try {
      for await (const frame of open(ctrl.signal)) {
        let obj: Record<string, unknown>;
        try { obj = JSON.parse(frame.data) as Record<string, unknown>; }
        catch { continue; } // a non-JSON frame does not bring the turn down
        const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined);
        if (handleFrame(kind, obj, t) === "end") break;
      }
    } catch (e) {
      if (!current()) return;
      // Queda de conexão: o plano pode ter avançado no servidor — busca o fresco em background.
      void refreshPlanRetry(t.sid ?? sidRef.current);
      // Proxy model-selection errors get their own message; the rest
      // segue o comportamento de sempre (banner de quota).
      const retryErr = t.retryUser ? retryErrorMessage(e) : null;
      if (retryErr) { toast(retryErr, "error"); return; }
      const modelErr = t.explicitModel ? describeSendModelError(e) : null;
      if (modelErr) setError(modelErr);
      else setQuotaHit(errorMessage(e));
    } finally {
      if (current()) {
        setRetrying(null);
        cancelRetryRef.current = null;
        stopRef.current = null;
        setStopping(false);
        setThinking(false);
        setMessages((p) => settleTools(t.attached ? dropEmptyAssistant(p) : p));
        setBusy(false);
        // Turn ended without `session`: return to the composer what was left unsent.
        const unsent = pendingEnqRef.current;
        pendingEnqRef.current = [];
        if (unsent.length) {
          restoreRef.current?.(unsent.map((x) => x.text).join("\n"));
          setError(tr("chat.err.enqueue"));
        }
        if (t.attached) await resync(t.sid ?? sidRef.current);
        void finishTurn(t.sid ?? sidRef.current);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handleFrame, setBusy]);

  /**
   * Reconciles the thread with the server when the stream did not deliver the reply
   * (background tab, late attach to an already finished turn). Only swaps if the
   * server has a reply the screen does not show.
   */
  async function resync(s: string | null) {
    if (!s || busyRef.current) return;
    const run = loadRef.current;
    try {
      const d = await api<{ messages?: HistoryRow[] }>("GET", `/api/sessions/${s}?${HISTORY_QS}`);
      if (busyRef.current || run !== loadRef.current || sidRef.current !== s) return;
      const history = historyToMsgs(d.messages ?? []);
      const srvLast = history[history.length - 1];
      const cur = messagesRef.current;
      const curLast = cur[cur.length - 1];
      if (srvLast?.role === "assistant" && srvLast.content
        && (history.length > cur.length || curLast?.role !== "assistant" || !curLast.content)) {
        setMessages(history);
      }
    } catch { /* keep what is on screen */ }
  }

  /** Context + snippet of the last message (sidebar) after each turn. */
  async function finishTurn(s: string | null) {
    void refreshContext(s);
    let snippet = "";
    if (s) {
      try {
        const d = await api<{ messages?: { role: string; content: string }[] }>("GET", `/api/sessions/${s}`);
        const last = (d.messages ?? []).at(-1);
        if (last) {
          const raw = String(last.content);
          const stamped = partialStamp(raw);
          snippet = (stamped ? stamped.rest || stamped.label : raw).replace(/\s+/g, " ").slice(0, 90);
        }
      } catch { /* ignora */ }
    }
    settledRef.current({ sid: s, snippet });
  }

  /** Busca o estado fresco do último plano vivo (GET /plans/plan) e aplica com
   * `applyFreshPlan`. Silencioso: falha nunca derruba o chat. `stillGood` diz
   * se o resultado ainda vale (thread/sessão não trocaram); devolve false só
   * quando o GET falhou (sinal de retry para quem chamou). */
  async function refreshPlan(stillGood: () => boolean): Promise<boolean> {
    const cur = lastThreadPlan(messagesRef.current);
    if (!cur || !PLAN_LIVE_STATUSES.includes(cur.plan.status)) return true;
    try {
      const d = await api<unknown>("GET", `/api/plans/plan?path=${encodeURIComponent(cur.path)}`);
      const fresh = parsePlanResult(d);
      if (fresh && stillGood() && !busyRef.current) setMessages((p) => applyFreshPlan(p, fresh));
      return true;
    } catch { return false; }
  }

  /** Queda do stream: tenta o plano fresco em 0s/5s/15s; desiste quando um
   * novo turno sobe (busy) ou a sessão troca. */
  async function refreshPlanRetry(s: string | null) {
    for (const ms of [0, 5000, 15000]) {
      await new Promise((r) => setTimeout(r, ms));
      if (busyRef.current || sidRef.current !== s) return;
      if (await refreshPlan(() => sidRef.current === s)) return;
    }
  }

  /** Sends to the turn in progress: becomes a queue chip (injected at the next tool boundary). */
  const enqueue = useCallback(async (text: string, botId: string, mode?: string) => {
    const s = sidRef.current;
    if (!s) {
      // 1º turno ainda esperando o frame `session`: guarda e envia quando chegar.
      pendingEnqRef.current.push({ text, botId, mode });
      return;
    }
    try {
      for await (const f of sseStream("POST", `${API}/stream`, buildChatBody({
        text, botId, sessionId: s, mode,
      }))) {
        if (f.event !== "queued") continue;
        const { qid } = JSON.parse(f.data) as { qid?: string };
        if (qid) setQueued((q) => (q.some((x) => x.qid === qid) ? q : [...q, { qid, text, mode: mode ?? "auto" }]));
      }
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409
        ? tr("chat.err.slashAttachBusy")
        : tr("chat.err.enqueue"));
    }
  }, []);

  flushEnqRef.current = () => {
    const items = pendingEnqRef.current;
    pendingEnqRef.current = [];
    for (const it of items) void enqueue(it.text, it.botId, it.mode);
  };

  const send = useCallback(async (a: SendArgs) => {
    if (busyRef.current) {
      if (a.attachments.length) {
        setError(tr("chat.err.attachBusy"));
        return;
      }
      await enqueue(a.text, a.botId, a.mode);
      return;
    }
    restoreRef.current = a.restoreInput;
    setMessages((p) => [
      ...p,
      { role: "user", content: a.text, attachments: a.attachments.length ? a.attachments : undefined },
      { role: "assistant", content: "" },
    ]);
    const payload = buildChatBody({
      text: a.text, botId: a.botId, sessionId: sidRef.current, model: a.model,
      mode: a.mode, reasoning: a.reasoning, attachments: a.attachments,
    });
    await runTurn((signal) => sseStream("POST", `${API}/stream`, payload, signal), {
      text: a.text, sid: sidRef.current, explicitModel: a.model, mode: payload.mode as string,
      cancelRequested: false, stopRequested: false,
    });
  }, [enqueue, runTurn]);

  /** Redoes the last turn (POST /retry-with). Only with a settled reply and no turn running. */
  const retryWith = useCallback(async (o: RetryOptions) => {
    const s = sidRef.current;
    if (!s || busyRef.current) return;
    const user = [...messagesRef.current].reverse().find((m) => m.role === "user");
    if (!user) return;
    await runTurn((signal) => sseStream("POST", `${API}/${s}/retry-with`, o, signal), {
      text: user.content, sid: s, retryUser: user, cancelRequested: false, stopRequested: false,
    });
  }, [runTurn]);

  /** Attaches to a turn already running on the server (reload, other tab/surface). */
  const attach = useCallback((s: string) => {
    if (busyRef.current) return;
    setMessages((p) => [...p, { role: "assistant", content: "" }]);
    void runTurn((signal) => sseStream("GET", `${API}/${s}/turn/stream`, undefined, signal), {
      text: "", sid: s, attached: true, cancelRequested: false, stopRequested: false,
    });
  }, [runTurn]);

  /** Retoma um turno pausado por cooldown de rate limit. */
  const resumePaused = useCallback(async () => {
    const s = sidRef.current;
    if (!s || busyRef.current) return;
    try {
      const d = await api<{ working_messages_json: string; user_message: string; model_id?: string }>(
        "POST", `/api/sessions/${s}/resume-paused`,
      );
      setPaused(null);
      setMessages((p) => [...p, { role: "assistant", content: "" }]);
      await runTurn((signal) => sseStream("POST", `${API}/stream`, {
        message: d.user_message || "resume", surface: "web", project_id: botIdRef.current,
        session_id: s, resume_working_messages_json: d.working_messages_json,
        ...(d.model_id ? { model: d.model_id } : {}),
      }, signal), { text: "", sid: s, attached: true, cancelRequested: false, stopRequested: false });
    } catch (e) {
      setError(e instanceof ApiError && e.status === 425
        ? tr("chat.err.cooldown")
        : tr("chat.err.resume"));
    }
  }, [runTurn]);

  const stop = useCallback(() => void stopRef.current?.(), []);
  const cancelRetry = useCallback(() => void cancelRetryRef.current?.(), []);

  const removeQueued = useCallback(async (qid: string) => {
    const s = sidRef.current;
    setQueued((q) => q.filter((x) => x.qid !== qid));
    if (!s) return;
    try { await api("DELETE", `${API}/${s}/queue/${qid}`); } catch { /* already injected */ }
  }, []);

  // ---- session event channel (HITL, queue, turns from other surfaces) ----
  const hitl = useHitl(sid, () => {
    // Um pedido "estacionado" retoma como tarefa destacada: reanexa quando o turno subir.
    const s = sidRef.current;
    if (!s) return;
    setTimeout(async () => {
      if (busyRef.current || sidRef.current !== s) return;
      try {
        const r = await api<{ running?: boolean }>("GET", `${API}/${s}/turn/active`);
        if (r.running) attach(s);
      } catch { /* sem turno */ }
    }, 500);
  });
  const hitlEventRef = useRef(hitl.onEvent);
  hitlEventRef.current = hitl.onEvent;

  const hitlRecoverRef = useRef(hitl.recover);
  hitlRecoverRef.current = hitl.recover;

  useEffect(() => {
    const es = eventsSid;
    if (!es) return;
    injectedRef.current = new Set();
    return subscribeSse(`${API}/${es}/events`, (kind, data) => {
      hitlEventRef.current(kind, data);
      if (kind === "tool_progress") {
        setMessages((p) => applyToolProgress(p, data));
      } else if (kind === "bot_dialog") {
        setMessages((p) => applyBotDialog(p, data as BotDialogEvent));
      } else if (kind === "user_enqueued" && typeof data.qid === "string") {
        const item = { qid: data.qid, text: String(data.text ?? "") };
        setQueued((q) => (q.some((x) => x.qid === item.qid) ? q : [...q, item]));
      } else if (kind === "queue_removed") {
        setQueued((q) => q.filter((x) => x.qid !== data.qid));
      } else if (kind === "user_injected") {
        setQueued((q) => q.filter((x) => x.qid !== data.qid));
        const text = String(data.text ?? "");
        const qid = typeof data.qid === "string" ? data.qid : "";
        if (qid) {
          if (injectedRef.current.has(qid)) return;
          injectedRef.current.add(qid);
        }
        if (text) {
          setMessages((p) => {
            // Already came via replay/history: this is the user's last utterance and it is still unanswered.
            let i = p.length - 1;
            while (i >= 0 && p[i].role !== "user") i--;
            if (i >= 0 && p[i].content === text
              && p.slice(i + 1).every((m) => !m.content && !m.tools?.length && !m.reasoning)) return p;
            return [...p, { role: "user", content: text }, { role: "assistant", content: "" }];
          });
        }
      } else if (kind === "turn_started" && !busyRef.current) {
        attach(es);
      }
    }, () => hitlRecoverRef.current(), () => hitlRecoverRef.current());
  }, [eventsSid, attach]);

  // ---- carga da thread ----------------------------------------------------
  const load = useCallback(async (botId: string, sessionOverride?: string) => {
    const run = ++loadRef.current;
    abortRef.current?.abort();
    runRef.current++;
    botIdRef.current = botId;
    setBusy(false);
    setStopping(false);
    setThinking(false);
    stopRef.current = null;
    cancelRetryRef.current = null;
    setSid(null);
    sessionModeRef.current?.(null);
    setMessages([]);
    setMarks([]);
    setCtx(null);
    setCompactedAt(null);
    setRetrying(null);
    setQueued([]);
    setPaused(null);
    pendingEnqRef.current = [];
    try {
      let target = sessionOverride;
      if (!target && botId) {
        target = (await api<{ session_id?: string }>("GET", `/api/bots/${botId}/thread`)).session_id;
      }
      if (!target || run !== loadRef.current) return;
      // sid already (HITL recovers pending items), but the /events channel only opens after history
      sidRef.current = target;
      setSidState(target);
      const detail = await api<{ messages?: HistoryRow[]; mode?: string }>("GET", `/api/sessions/${target}?${HISTORY_QS}`);
      const { messages: history, dropped } = historyToThread(detail.messages ?? []);
      if (run !== loadRef.current) return;
      if (typeof detail.mode === "string") sessionModeRef.current?.(detail.mode);
      setMessages(history);
      // Questions that compaction left unanswered leave the screen; a divider notes it.
      setMarks(dropped ? [{ at: 0, kind: "compacted", text: tr("chat.mark.compacted", { n: dropped }) }] : []);
      setEventsSid(target);
      void refreshContext(target);
      // O último plano vivo pode ter avançado desde o history: busca o fresco em background.
      void refreshPlan(() => run === loadRef.current);
      // Turn in progress (page reload) → keep rendering; otherwise, pause for cooldown.
      const active = await api<{ running?: boolean }>("GET", `${API}/${target}/turn/active`).catch(() => null);
      if (run !== loadRef.current) return;
      if (active?.running) { attach(target); return; }
      const p = await api<{ paused?: boolean; remaining_seconds?: number; error_detail?: string }>(
        "GET", `/api/sessions/${target}/paused`,
      ).catch(() => null);
      if (run === loadRef.current && p?.paused) {
        setPaused({ retryAt: Date.now() + (p.remaining_seconds ?? 0) * 1000, reason: p.error_detail });
      }
    } catch (e) {
      if (run === loadRef.current) setError(errorMessage(e));
    }
  }, [attach, refreshContext, setBusy, setSid]);

  // Back on the tab: if nothing is running, check whether the server replied while the tab slept.
  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "visible" && !busyRef.current) void resync(sidRef.current);
    };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => () => { abortRef.current?.abort(); }, []);

  /** A message landed outside a turn (a background run wrote to this chat). */
  const refresh = useCallback(async () => {
    const s = sidRef.current;
    if (!s || busyRef.current) return;
    const run = loadRef.current;
    try {
      const d = await api<{ messages?: HistoryRow[] }>("GET", `/api/sessions/${s}?${HISTORY_QS}`);
      if (busyRef.current || run !== loadRef.current || sidRef.current !== s) return;
      const { messages: history, dropped } = historyToThread(d.messages ?? []);
      setMessages(history);
      setMarks(dropped ? [{ at: 0, kind: "compacted", text: tr("chat.mark.compacted", { n: dropped }) }] : []);
    } catch { /* keep what is on screen */ }
  }, []);

  // ---- history actions ---------------------------------------------
  const reload = useCallback(() => load(botIdRef.current, sidRef.current ?? undefined), [load]);

  const undoLastTurn = useCallback(async () => {
    const s = sidRef.current;
    if (!s) return;
    setError("");
    try {
      await api("DELETE", `/api/sessions/${s}/messages/last`);
      await load(botIdRef.current);
    } catch (e) { setError(errorMessage(e)); }
  }, [load]);

  /** Resend after an empty reply: removes the failed exchange and resends the text. */
  const resendFailed = useCallback(async (a: Omit<SendArgs, "text">, lastUserText: string) => {
    const s = sidRef.current;
    if (!s || busyRef.current || !lastUserText) return;
    setError("");
    try {
      await api("DELETE", `/api/sessions/${s}/messages/last`);
      setMessages((prev) => {
        const copy = [...prev];
        while (copy.length && copy[copy.length - 1].role !== "user") copy.pop();
        if (copy.length) copy.pop();
        return copy;
      });
      await send({ ...a, text: lastUserText });
    } catch (e) { setError(errorMessage(e)); }
  }, [send]);

  /** Rollback de contexto: trunca antes da mensagem e devolve o texto ao composer. */
  const rewindTo = useCallback(async (seq: number | undefined, content: string, restoreInput: (t: string) => void) => {
    const s = sidRef.current;
    if (!s || busyRef.current || seq === undefined) return;
    setError("");
    try {
      await api("PATCH", `/api/sessions/${s}/truncate`, { before_seq: seq });
      restoreInput(content);
      await load(botIdRef.current);
      flash(tr("chat.notice.rewound"), 4500);
    } catch (e) { setError(errorMessage(e)); }
  }, [load, flash]);

  /** Archives the conversation with a summary and starts a new context. Returns the new sid. */
  const clearContext = useCallback(async (): Promise<string | null> => {
    const s = sidRef.current;
    if (!s) return null;
    setError("");
    setClearing(true);
    try {
      const r = await api<{ session_id: string; archived?: string; rotated?: boolean; summarized?: boolean }>(
        "POST", `/api/sessions/${s}/clear-context`,
      );
      if (r.rotated === false) { flash(tr("chat.notice.nothingToClear")); return null; }
      setSid(r.session_id);
      setMessages([]);
      setCtx(null);
      setCompactedAt(null);
      // old session state does not leak into the new one (HITL resets when the sid changes)
      setQueued([]);
      setPaused(null);
      setRetrying(null);
      cancelRetryRef.current = null;
      setThinking(false);
      setMarks([{
        at: 0, kind: "cleared",
        text: r.summarized === false
          ? tr("chat.mark.clearedNoSummary")
          : tr("chat.mark.cleared"),
        archivedSid: r.archived || undefined,
      }]);
      return r.session_id;
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409
        ? tr("chat.err.clearBusy")
        : errorMessage(e));
      return null;
    } finally {
      setClearing(false);
    }
  }, [flash, setSid]);

  const resetThread = useCallback(() => {
    loadRef.current++;
    setSid(null);
    sessionModeRef.current?.(null);
    setMessages([]);
  }, [setSid]);

  return {
    refresh,
    sid, messages, marks, ctx, compactedAt, busy, thinking, retrying, stopping, queued, runningMode, paused, clearing,
    error, quotaHit, notice, hitl,
    setError, flash, setMessages,
    load, reload, resetThread, send, retryWith, stop, cancelRetry, removeQueued, resumePaused,
    undoLastTurn, resendFailed, rewindTo, clearContext,
  };
}

