// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { api } from "../../api";

export type ApprovalStatus = "pending" | "approved" | "denied" | "expired";

export type Approval = {
  id: string;
  device_id: string;
  device_name: string;
  summary: string;
  bot: { id: string; name: string };
  app: string;
  destructive: boolean;
  created_at: string;
  expires_at: string;
};

export type DecidedApproval = Approval & {
  status: ApprovalStatus;
  decided_by: string | null;
  decided_at: string | null;
};

export type AwayDevice = { device_id: string; name: string; until: string | null; apps: string[] };

export type ApprovalsState = { away: AwayDevice[]; pending: Approval[]; recent: DecidedApproval[] };

export const fetchApprovals = () => api<ApprovalsState>("GET", "/api/satellite/approvals");

/** Approving requires the account password every time; denying sends none. */
export const decideApproval = (id: string, decision: "approve" | "deny", password = "") =>
  api<DecidedApproval>("POST", `/api/satellite/approvals/${encodeURIComponent(id)}/decide`, { decision, password });

export const haltDesktop = (deviceId: string) =>
  api<{ ok: boolean }>("POST", `/api/satellite/${encodeURIComponent(deviceId)}/desktop-halt`);
