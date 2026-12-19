// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Helper único para avisos nativos e sons, respeitando as preferências de
// Configurações › Notificações (`nxp-notif-prefs`).
import { getNotifPrefs } from "../settings/prefs";

/** Aviso nativo: só se habilitado, permitido pelo navegador e com a aba fora de foco. */
export function notifyDesktop(title: string, body?: string, onClick?: () => void): void {
  if (!getNotifPrefs().desktop) return;
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  if (document.visibilityState === "visible" && document.hasFocus()) return;
  try {
    const n = new Notification(title, { body, tag: title });
    if (onClick) n.onclick = () => { window.focus(); onClick(); n.close(); };
  } catch {
    /* ambiente sem suporte */
  }
}

/** Bip curto via WebAudio; só se o som estiver habilitado. */
export function playNotifSound(): void {
  if (!getNotifPrefs().sound) return;
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.15, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.35);
    osc.onended = () => void ctx.close();
  } catch {
    /* autoplay bloqueado */
  }
}

export function notify(title: string, body?: string, onClick?: () => void): void {
  notifyDesktop(title, body, onClick);
  playNotifSound();
}
