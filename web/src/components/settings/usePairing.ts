// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Fluxo comum dos diálogos de pareamento (extensão do Chrome, app do iPhone):
// 1) confirmar a senha (tíquete curto) → 2) gerar o credencial de uso único → contagem regressiva.
// Fechar o diálogo apaga senha, tíquete e credencial da memória da tela.

import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "../../api";
import { errorMessage } from "../../i18n";
import { reauthForPairing } from "./satelliteApi";

export function usePairing<T extends { expires_at: string }>(
  open: boolean,
  create: (ticket: string) => Promise<T>,
) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [ticket, setTicket] = useState<{ value: string; expiresAt: number } | null>(null);
  const [pair, setPair] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    if (open) {
      api<{ email?: string }>("GET", "/auth/me").then((m) => setEmail(m.email ?? "")).catch(() => {});
    } else {
      setPassword("");
      setTicket(null);
      setPair(null);
      setError("");
    }
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [open]);

  const ticketValid = ticket !== null && ticket.expiresAt > now;

  const generate = useCallback(
    async (value: string) => {
      setError("");
      try {
        setPair(await create(value));
      } catch (e) {
        if (e instanceof ApiError && e.status === 403) setTicket(null); // tíquete venceu: pede a senha de novo
        setPair(null);
        setError(errorMessage(e));
      }
    },
    [create],
  );

  async function confirmPassword(e: React.FormEvent) {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setError("");
    try {
      const r = await reauthForPairing(password);
      setPassword("");
      const tk = { value: r.ticket, expiresAt: Date.parse(r.expires_at) };
      setTicket(tk);
      await generate(tk.value);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const left = pair ? Date.parse(pair.expires_at) - now : 0;
  return {
    email,
    password,
    setPassword,
    busy,
    error,
    pair,
    left,
    expired: pair !== null && left <= 0,
    stage: (ticketValid || pair ? "code" : "password") as "code" | "password",
    confirmPassword,
    another: () => (ticketValid && ticket ? void generate(ticket.value) : setPair(null)),
  };
}

export function fmtLeft(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
