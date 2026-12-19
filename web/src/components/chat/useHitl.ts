// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import { toast } from "../ui";
import { t } from "../../i18n";
import type { UserRequest } from "./chatUtils";

type Pending = UserRequest & { session_id?: string };

/**
 * Fila de pedidos `ask_user` da sessão aberta. Os pedidos chegam pelo canal
 * /chat/{sid}/events (alimentado por `onEvent`); ao abrir a sessão também
 * recuperamos o que já estava pendente (recarga de página): o pedido vivo
 * em /chat/{sid}/pending e os "estacionados" em /notifications/pending.
 */
export function useHitl(sid: string | null, onAnswered: () => void) {
  const [queue, setQueue] = useState<UserRequest[]>([]);
  const [minimized, setMinimized] = useState(false);
  const [answering, setAnswering] = useState(false);
  const answeredRef = useRef(onAnswered);
  answeredRef.current = onAnswered;

  // Pedidos já vistos / já resolvidos nesta sessão: `recover()` roda a cada
  // abertura/reconexão e não pode reabrir um diálogo minimizado nem ressuscitar
  // um pedido respondido (era o "pisca" do popup).
  const seenRef = useRef<Set<string>>(new Set());
  const resolvedRef = useRef<Set<string>>(new Set());

  const add = useCallback((r: UserRequest) => {
    if (!r?.request_id || resolvedRef.current.has(r.request_id)) return;
    if (seenRef.current.has(r.request_id)) return;
    seenRef.current.add(r.request_id);
    setQueue((q) => (q.some((x) => x.request_id === r.request_id) ? q : [...q, r]));
    setMinimized(false);
  }, []);

  const drop = useCallback((requestId: string) => {
    resolvedRef.current.add(requestId);
    setQueue((q) => q.filter((x) => x.request_id !== requestId));
  }, []);

  // Nota: /chat/{sid}/events e /chat/{sid}/pending NÃO são filtrados por
  // `suppress_web_prompt` de propósito (hitl_routing.py): numa sessão do painel
  // do Chrome aberta na web o prompt tem de ser respondível aqui. O filtro vale
  // só para o canal global e para /notifications/pending, que já saem filtrados.
  const sidRef = useRef(sid);
  sidRef.current = sid;
  /** Recupera pendências da sessão (abertura e reconexão do canal /events). */
  const recover = useCallback(async () => {
    const s = sidRef.current;
    if (!s) return;
    const stale = () => sidRef.current !== s;
    try {
      const live = await api<{ pending: UserRequest | null }>("GET", `/api/chat/${s}/pending`);
      if (!stale() && live.pending) add(live.pending);
    } catch { /* sem pendência recuperável */ }
    try {
      const all = await api<{ pending: Pending[] }>("GET", "/api/notifications/pending");
      if (stale()) return;
      for (const p of all.pending ?? []) if (p.session_id === s) add(p);
    } catch { /* idem */ }
  }, [add]);

  // `load()` zera o sid (null) e o repõe — mesmo na recarga da MESMA sessão. Limpar
  // a fila nessa passagem derrubava o diálogo aberto (o "pisca" do popup de
  // confirmação). A fila só é descartada ao trocar para OUTRA sessão.
  const lastSidRef = useRef<string | null>(null);
  useEffect(() => {
    if (sid === null) return;
    if (lastSidRef.current !== sid) {
      setQueue([]);
      setMinimized(false);
      seenRef.current = new Set();
      resolvedRef.current = new Set();
    }
    lastSidRef.current = sid;
    void recover();
  }, [sid, recover]);

  const onEvent = useCallback((kind: string, data: Record<string, unknown>) => {
    if (kind === "user_request") add(data as unknown as UserRequest);
    else if (kind === "user_request_cancelled" || kind === "user_request_answered") {
      // Respondido em outra superfície (extensão, iOS, push) ou cancelado: o cartão some.
      drop(String(data.request_id ?? ""));
    }
  }, [add, drop]);

  const current = queue[0] ?? null;

  const inflightRef = useRef(false);
  const answer = useCallback(async (value: string | Record<string, unknown>) => {
    if (!sid || !current || inflightRef.current) return;
    inflightRef.current = true;
    const encoded = typeof value === "string" ? value : JSON.stringify(value);
    setAnswering(true);
    try {
      await api("POST", `/api/chat/${sid}/respond`, { request_id: current.request_id, answer: encoded });
      drop(current.request_id);
      answeredRef.current();
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) {
        toast(t("chat.hitl.expired"), "error");
        drop(current.request_id);
      } else {
        toast(t("chat.hitl.sendFailed"), "error");
      }
    } finally {
      inflightRef.current = false;
      setAnswering(false);
    }
  }, [sid, current, drop]);

  /** Cancela a operação inteira (derruba o pedido e o turno que espera). */
  const cancel = useCallback(async () => {
    if (!sid || !current) return;
    setAnswering(true);
    try {
      await api("POST", `/api/chat/${sid}/hitl/${current.request_id}/cancel`);
    } catch { /* já resolvido */ }
    drop(current.request_id);
    setAnswering(false);
  }, [sid, current, drop]);

  return { current, minimized, setMinimized, answering, answer, cancel, onEvent, recover };
}
