import { useCallback, useEffect, useRef, useState } from "react";
import { api, sseStream, ApiError } from "../../api";
import { subscribeSse } from "../apps/http";
import { describeSendModelError } from "../../apiModels";
import { parseRouting, retryErrorMessage, type RetryOptions } from "../../apiRouting";
import { toast } from "../ui";
import type { ContextSnapshot } from "./ContextRing";
import {
  type Msg, type MsgAttachment, type QueuedItem, type ThreadMark, type BotRef,
  splitHistoryContent, toSnapshot, partialStamp,
} from "./chatUtils";
import {
  appendDelta, appendReasoning, applyToolEvent, dropEmptyAssistant, setBot, settleTools,
} from "./streamEvents";
import { applyToolProgress } from "./toolProgress";
import { useHitl } from "./useHitl";

type Frame = { event?: string; data: string };
type OpenStream = (signal: AbortSignal) => AsyncIterable<Frame>;

/** Estado mutável de UM turno (o laço do stream não vive em React state). */
type Turn = {
  /** Texto enviado — devolvido ao composer se o usuário cancelar o retry. */
  text: string;
  sid: string | null;
  explicitModel?: string;
  /** Reanexado a um turno já em curso (não há bolhas otimistas). */
  attached?: boolean;
  cancelRequested: boolean;
  stopRequested: boolean;
  /** retry-with: a fala do usuário refeita (reposta no `retry_of`). */
  retryUser?: Msg;
};

export type SendArgs = {
  text: string;
  botId: string;
  /** Modelo explícito ("" = automático). */
  model: string;
  /** Raciocínio do composer ("auto"/ausente = não envia). */
  reasoning?: string;
  attachments: MsgAttachment[];
  restoreInput: (text: string) => void;
};

export type Paused = { retryAt: number; reason?: string };

const API = "/api/chat";

/**
 * Estado e laço de stream do chat: histórico, turno em curso (POST
 * /chat/stream), reanexo a um turno já rodando (/turn/stream), fila de
 * mensagens, pedidos HITL e marcos do fio. A tela só renderiza.
 */
export function useChatStream(opts: {
  onSettled: (info: { sid: string | null; snippet: string }) => void;
}) {
  const [sid, setSidState] = useState<string | null>(null);
  // Sessão cujo canal /events pode abrir: só depois do histórico aplicado, para
  // um `turn_started` não reanexar e ter os deltas apagados pelo setMessages.
  const [eventsSid, setEventsSid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [busy, setBusyState] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [hint, setHint] = useState<{ tier?: string | null; domain?: string | null } | null>(null);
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
  const settledRef = useRef(opts.onSettled);
  settledRef.current = opts.onSettled;
  const restoreRef = useRef<((t: string) => void) | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Mensagens digitadas antes do `session` do 1º turno chegar (sem sid p/ enfileirar). */
  const pendingEnqRef = useRef<{ text: string; botId: string }[]>([]);
  const flushEnqRef = useRef<() => void>(() => {});
  /** qids de `user_injected` já aplicados (replay do canal não duplica a bolha). */
  const injectedRef = useRef(new Set<string>());

  const setSid = useCallback((v: string | null) => {
    sidRef.current = v; setSidState(v); setEventsSid(v);
  }, []);
  const setBusy = useCallback((v: boolean) => { busyRef.current = v; setBusyState(v); setHint(null); }, []);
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
    } catch { /* o anel some em silêncio — nunca bloqueia o chat */ }
  }, []);

  const noteCompaction = useCallback((detail: { messages_before?: number; messages_after?: number }) => {
    const n = Math.max(0, Number(detail.messages_before ?? 0) - Number(detail.messages_after ?? 0));
    setCompactedAt(new Date());
    setMarks((prev) => [...prev, {
      at: messagesLenRef.current,
      kind: "compacted",
      text: n
        ? `Conversa resumida · ${n} mensagens antigas viraram resumo — o assistente ainda consegue buscá-las`
        : "Conversa resumida para caber no contexto — o assistente ainda consegue buscar o que saiu",
    }]);
  }, []);

  // ---- laço do stream ---------------------------------------------------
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
        setHint({ tier: obj.tier as string | null, domain: obj.domain as string | null });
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
        // O servidor já removeu a última troca: some com ela e refaz a fala do usuário.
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
        setRetrying("O modelo não respondeu — tentando de novo…");
        cancelRetryRef.current = async () => {
          t.cancelRequested = true;
          cancelRetryRef.current = null;
          setRetrying(null);
          try { await api("POST", `${API}/${t.sid}/cancel?rollback=true`); } catch { /* já terminou */ }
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
          setQuotaHit("Quota excedida — aguarde a próxima semana ou use um reset.");
        }
        if (obj.reason === "cancelled" && t.cancelRequested) {
          // Parar mantém o que já foi respondido; só a bolha vazia sai.
          if (t.stopRequested) setMessages(dropEmptyAssistant);
          return;
        }
        setError(String(obj.detail ?? "O modelo não respondeu."));
        setMessages(dropEmptyAssistant);
        return;
      }
      case "done": {
        setRetrying(null);
        setThinking(false);
        const reply = obj.reply as string | undefined;
        const routing = parseRouting(obj.routing);
        setMessages((p) => {
          const last = p[p.length - 1];
          let filled = reply && last?.role === "assistant" && !last.content
            ? [...p.slice(0, -1), { ...last, content: reply }]
            : p;
          const tail = filled[filled.length - 1];
          if (routing && tail?.role === "assistant") filled = [...filled.slice(0, -1), { ...tail, routing }];
          return settleTools(filled);
        });
        if (typeof obj.session_id === "string" && obj.session_id) { t.sid = obj.session_id; setSid(obj.session_id); }
        return; // o turno pode encadear outro — só `turn_settled` encerra
      }
      case "turn_settled":
        return "end";
    }
  }, [noteCompaction, setSid]);

  /** Executa um turno do começo ao fim e atualiza o estado ao terminar. */
  const runTurn = useCallback(async (open: OpenStream, t: Turn) => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const mine = ++runRef.current;
    const current = () => runRef.current === mine;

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
      try { await api("POST", `${API}/${sidRef.current}/cancel`); } catch { /* já terminou */ }
    };
    try {
      for await (const frame of open(ctrl.signal)) {
        let obj: Record<string, unknown>;
        try { obj = JSON.parse(frame.data) as Record<string, unknown>; }
        catch { continue; } // frame que não é JSON não derruba o turno
        const kind = frame.event ?? (obj.kind as string | undefined) ?? (obj.type as string | undefined);
        if (handleFrame(kind, obj, t) === "end") break;
      }
    } catch (e) {
      if (!current()) return;
      // Erros de seleção de modelo do proxy ganham mensagem própria; o resto
      // segue o comportamento de sempre (banner de quota).
      const retryErr = t.retryUser ? retryErrorMessage(e) : null;
      if (retryErr) { toast(retryErr, "error"); return; }
      const modelErr = t.explicitModel ? describeSendModelError(e) : null;
      if (modelErr) setError(modelErr);
      else setQuotaHit(String(e));
    } finally {
      if (current()) {
        setRetrying(null);
        cancelRetryRef.current = null;
        stopRef.current = null;
        setStopping(false);
        setThinking(false);
        setMessages((p) => settleTools(t.attached ? dropEmptyAssistant(p) : p));
        setBusy(false);
        // Turno acabou sem `session`: devolve ao composer o que ficou sem enviar.
        const unsent = pendingEnqRef.current;
        pendingEnqRef.current = [];
        if (unsent.length) {
          restoreRef.current?.(unsent.map((x) => x.text).join("\n"));
          setError("Não foi possível enfileirar a mensagem.");
        }
        if (t.attached) await resync(t.sid ?? sidRef.current);
        void finishTurn(t.sid ?? sidRef.current);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handleFrame, setBusy]);

  /**
   * Reconcilia a thread com o servidor quando o stream não entregou a resposta
   * (aba em segundo plano, anexo tardio a turno já concluído). Só troca se o
   * servidor tem uma resposta que a tela não mostra.
   */
  async function resync(s: string | null) {
    if (!s || busyRef.current) return;
    const run = loadRef.current;
    try {
      const d = await api<{ messages?: { role: string; content: unknown; seq?: number; pinned?: boolean; feedback?: "up" | "down" | null; bot?: BotRef | null; team_pass?: string }[] }>(
        "GET", `/api/sessions/${s}`,
      );
      if (busyRef.current || run !== loadRef.current || sidRef.current !== s) return;
      const history: Msg[] = (d.messages ?? [])
        .filter((m) => m.role === "user" || m.role === "assistant")
        .map((m) => ({
          role: m.role as Msg["role"],
          ...splitHistoryContent(m.content),
          seq: m.seq, pinned: m.pinned, feedback: m.feedback ?? null, bot: m.bot ?? null, team_pass: m.team_pass,
        }));
      const srvLast = history[history.length - 1];
      const cur = messagesRef.current;
      const curLast = cur[cur.length - 1];
      if (srvLast?.role === "assistant" && srvLast.content
        && (history.length > cur.length || curLast?.role !== "assistant" || !curLast.content)) {
        setMessages(history);
      }
    } catch { /* mantém o que está na tela */ }
  }

  /** Contexto + trecho da última mensagem (sidebar) depois de cada turno. */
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

  /** Envia ao turno em curso: vira chip na fila (injeção na próxima fronteira de tool). */
  const enqueue = useCallback(async (text: string, botId: string) => {
    const s = sidRef.current;
    if (!s) {
      // 1º turno ainda esperando o frame `session`: guarda e envia quando chegar.
      pendingEnqRef.current.push({ text, botId });
      return;
    }
    try {
      for await (const f of sseStream("POST", `${API}/stream`, {
        message: text, surface: "web", project_id: botId, session_id: s,
      })) {
        if (f.event !== "queued") continue;
        const { qid } = JSON.parse(f.data) as { qid?: string };
        if (qid) setQueued((q) => (q.some((x) => x.qid === qid) ? q : [...q, { qid, text }]));
      }
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409
        ? "Comandos com / e anexos só podem ser enviados quando a resposta terminar."
        : "Não foi possível enfileirar a mensagem.");
    }
  }, []);

  flushEnqRef.current = () => {
    const items = pendingEnqRef.current;
    pendingEnqRef.current = [];
    for (const it of items) void enqueue(it.text, it.botId);
  };

  const send = useCallback(async (a: SendArgs) => {
    if (busyRef.current) {
      if (a.attachments.length) {
        setError("Anexos só podem ser enviados quando a resposta terminar.");
        return;
      }
      await enqueue(a.text, a.botId);
      return;
    }
    restoreRef.current = a.restoreInput;
    setMessages((p) => [
      ...p,
      { role: "user", content: a.text, attachments: a.attachments.length ? a.attachments : undefined },
      { role: "assistant", content: "" },
    ]);
    const payload: Record<string, unknown> = { message: a.text, surface: "web", project_id: a.botId };
    if (sidRef.current) payload.session_id = sidRef.current;
    if (a.model) payload.model = a.model;
    if (a.reasoning && a.reasoning !== "auto") payload.inference = { reasoning: a.reasoning };
    if (a.attachments.length) {
      payload.attachments = a.attachments.map((x) => ({ vault_path: x.vaultPath, mime_type: x.mime }));
    }
    await runTurn((signal) => sseStream("POST", `${API}/stream`, payload, signal), {
      text: a.text, sid: sidRef.current, explicitModel: a.model,
      cancelRequested: false, stopRequested: false,
    });
  }, [enqueue, runTurn]);

  /** Refaz o último turno (POST /retry-with). Só com resposta assentada e sem turno rodando. */
  const retryWith = useCallback(async (o: RetryOptions) => {
    const s = sidRef.current;
    if (!s || busyRef.current) return;
    const user = [...messagesRef.current].reverse().find((m) => m.role === "user");
    if (!user) return;
    await runTurn((signal) => sseStream("POST", `${API}/${s}/retry-with`, o, signal), {
      text: user.content, sid: s, retryUser: user, cancelRequested: false, stopRequested: false,
    });
  }, [runTurn]);

  /** Anexa a um turno que já roda no servidor (recarga, outra aba/superfície). */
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
        ? "O limite do provedor ainda não liberou — aguarde o contador."
        : "Não foi possível retomar o turno pausado.");
    }
  }, [runTurn]);

  const stop = useCallback(() => void stopRef.current?.(), []);
  const cancelRetry = useCallback(() => void cancelRetryRef.current?.(), []);

  const removeQueued = useCallback(async (qid: string) => {
    const s = sidRef.current;
    setQueued((q) => q.filter((x) => x.qid !== qid));
    if (!s) return;
    try { await api("DELETE", `${API}/${s}/queue/${qid}`); } catch { /* já injetada */ }
  }, []);

  // ---- canal de eventos da sessão (HITL, fila, turnos de outras superfícies) ----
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
            // Já veio por replay/histórico: a última fala do usuário é esta e ainda não foi respondida.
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
    }, () => hitlRecoverRef.current());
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
      // sid já (o HITL recupera pendências), mas o canal /events só abre após o histórico
      sidRef.current = target;
      setSidState(target);
      const detail = await api<{
        messages?: { role: string; content: unknown; seq?: number; pinned?: boolean; feedback?: "up" | "down" | null; bot?: BotRef | null; team_pass?: string }[];
      }>("GET", `/api/sessions/${target}`);
      const history: Msg[] = (detail.messages ?? [])
        .filter((m) => m.role === "user" || m.role === "assistant")
        .map((m) => ({
          role: m.role as Msg["role"],
          ...splitHistoryContent(m.content),
          seq: m.seq, pinned: m.pinned, feedback: m.feedback ?? null, bot: m.bot ?? null, team_pass: m.team_pass,
        }));
      if (run !== loadRef.current) return;
      setMessages(history);
      setEventsSid(target);
      void refreshContext(target);
      // Turno em curso (recarga da página) → continua renderizando; senão, pausa por cooldown.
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
      if (run === loadRef.current) setError(String(e));
    }
  }, [attach, refreshContext, setBusy, setSid]);

  // Voltou para a aba: se nada está rodando, confere se o servidor respondeu enquanto a aba dormia.
  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "visible" && !busyRef.current) void resync(sidRef.current);
    };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => () => { abortRef.current?.abort(); }, []);

  // ---- ações sobre o histórico ---------------------------------------------
  const reload = useCallback(() => load(botIdRef.current, sidRef.current ?? undefined), [load]);

  const undoLastTurn = useCallback(async () => {
    const s = sidRef.current;
    if (!s) return;
    setError("");
    try {
      await api("DELETE", `/api/sessions/${s}/messages/last`);
      await load(botIdRef.current);
    } catch (e) { setError(String(e)); }
  }, [load]);

  /** Reenvio após resposta vazia: remove a troca falhada e reenvia o texto. */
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
    } catch (e) { setError(String(e)); }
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
      flash("Contexto retrocedido — o que veio depois foi removido; sua mensagem voltou no composer.", 4500);
    } catch (e) { setError(String(e)); }
  }, [load, flash]);

  /** Arquiva a conversa com resumo e começa um contexto novo. Devolve o novo sid. */
  const clearContext = useCallback(async (): Promise<string | null> => {
    const s = sidRef.current;
    if (!s) return null;
    setError("");
    setClearing(true);
    try {
      const r = await api<{ session_id: string; archived?: string; rotated?: boolean; summarized?: boolean }>(
        "POST", `/api/sessions/${s}/clear-context`,
      );
      if (r.rotated === false) { flash("Nada para limpar ainda — converse primeiro."); return null; }
      setSid(r.session_id);
      setMessages([]);
      setCtx(null);
      setCompactedAt(null);
      // estado da sessão antiga não vaza para a nova (o HITL zera ao trocar o sid)
      setQueued([]);
      setPaused(null);
      setRetrying(null);
      cancelRetryRef.current = null;
      setThinking(false);
      setMarks([{
        at: 0, kind: "cleared",
        text: r.summarized === false
          ? "Contexto novo · a conversa anterior foi arquivada (sem resumo; o assistente ainda pode buscá-la)"
          : "Contexto novo · a conversa anterior foi arquivada com um resumo que o assistente já conhece",
        archivedSid: r.archived || undefined,
      }]);
      return r.session_id;
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409
        ? "Há uma resposta em andamento — espere terminar para limpar o contexto."
        : String(e));
      return null;
    } finally {
      setClearing(false);
    }
  }, [flash, setSid]);

  const resetThread = useCallback(() => {
    loadRef.current++;
    setSid(null);
    setMessages([]);
  }, [setSid]);

  return {
    sid, messages, marks, ctx, compactedAt, busy, thinking, hint, retrying, stopping, queued, paused, clearing,
    error, quotaHit, notice, hitl,
    setError, flash, setMessages,
    load, reload, resetThread, send, retryWith, stop, cancelRetry, removeQueued, resumePaused,
    undoLastTurn, resendFailed, rewindTo, clearContext,
  };
}

