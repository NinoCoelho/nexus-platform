// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// What GET /m365/status says about the workflow triggers, reduced to what is worth telling the user.

export type M365Trigger = {
  event: string; minutes_before?: number; chat_id?: string; team_id?: string; channel_id?: string; drive_id?: string;
  ok_at?: string; error?: string; error_at?: string; gap_at?: string;
};
export type M365Health = {
  enabled: boolean; allowed: boolean; connected: boolean;
  expired_at?: string; triggers?: M365Trigger[]; triggers_rejected?: boolean;
};
/** `key` completes `settings.m365.health.<key>`; `settings` = the fix is in Settings > Microsoft 365. */
export type HealthNotice = { key: string; at?: string; settings?: boolean };

const GAP_SHOWN_MS = 7 * 86_400_000;
const FIX_IN_SETTINGS = new Set(["denied", "expired"]);
const TARGET = ["chat_id", "team_id", "channel_id", "drive_id"] as const;

export function connectionNotice(st: M365Health): HealthNotice | null {
  if (!st.allowed || !st.enabled) return { key: "off" };
  if (st.connected) return null;
  return st.expired_at ? { key: "expired", at: st.expired_at, settings: true } : { key: "notConnected", settings: true };
}

export function triggerNotices(tr: M365Trigger, now = Date.now()): HealthNotice[] {
  const out: HealthNotice[] = [];
  if (tr.error) out.push({ key: tr.error, at: tr.error_at, settings: FIX_IN_SETTINGS.has(tr.error) });
  if (tr.gap_at && now - new Date(tr.gap_at).getTime() < GAP_SHOWN_MS) out.push({ key: "gap", at: tr.gap_at });
  return out;
}

/** The declared trigger that watches the same thing as this one of the editor. */
export function findTrigger(st: M365Health, config: Record<string, unknown>): M365Trigger | undefined {
  const chat = Boolean(config.chat_id); // a chat wins over team + channel, as in the engine
  return st.triggers?.find((x) => x.event === config.event && TARGET.every((k) => {
    const mine = chat && (k === "team_id" || k === "channel_id") ? "" : config[k] ?? "";
    return (x[k] ?? "") === mine;
  }));
}

export function editorNotices(st: M365Health, config: Record<string, unknown>, now = Date.now()): HealthNotice[] {
  const conn = connectionNotice(st);
  if (conn) return [conn];
  const tr = findTrigger(st, config);
  return [...(st.triggers_rejected ? [{ key: "rejected" }] : []), ...(tr ? triggerNotices(tr, now) : [])];
}
