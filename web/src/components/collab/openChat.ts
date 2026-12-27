// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Which conversation is on screen. Its notices count as read; the inbox hook listens.

export const NOTICES_EVENT = "nxp-notices";

let current: string | null = null;

export const openChatSession = (): string | null => current;

export const refreshNotices = (): void => { window.dispatchEvent(new Event(NOTICES_EVENT)); };

export function setOpenChat(sessionId: string | null): void {
  current = sessionId;
  if (sessionId) refreshNotices();
}
