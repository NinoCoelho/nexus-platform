// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Pure logic of the backup screens (tested by model.test.mjs). */
import type { Destination, DestType } from "./types";

export const GB = 1024 ** 3;

export const POLICY_KEYS = [
  "keep_last", "keep_daily", "keep_weekly", "keep_monthly", "max_age_days", "max_gb", "min_copies",
] as const;
export type PolicyKey = (typeof POLICY_KEYS)[number];
export type PolicyForm = Record<PolicyKey, string>;

export function policyToForm(policy: Record<string, number> = {}): PolicyForm {
  const form = Object.fromEntries(POLICY_KEYS.map((k) => [k, policy[k] ? String(policy[k]) : ""])) as PolicyForm;
  if (policy.max_bytes) form.max_gb = String(Math.round((policy.max_bytes / GB) * 100) / 100);
  return form;
}

/** Empty or zero = rule off (omitted). The volume is typed in GB and sent in bytes. */
export function policyFromForm(form: PolicyForm): Record<string, number> {
  const out: Record<string, number> = {};
  for (const key of POLICY_KEYS) {
    const n = Number(String(form[key]).replace(",", "."));
    if (!Number.isFinite(n) || n <= 0) continue;
    if (key === "max_gb") out.max_bytes = Math.round(n * GB);
    else if (Math.floor(n) > 0) out[key] = Math.floor(n);
  }
  return out;
}

export interface DestForm {
  type: DestType;
  path: string;
  endpoint: string;
  region: string;
  bucket: string;
  prefix: string;
  access_key: string;
  secret_key: string;
  host: string;
  port: string;
  user: string;
  private_key: string;
  public_key: string;
  host_key: string;
  /** SFTP: the person checked the fingerprint of `host_key`. */
  confirmed: boolean;
  fingerprint: string;
}

export function destForm(d?: Destination): DestForm {
  return {
    type: d?.type ?? "local",
    path: d?.path ?? "",
    endpoint: d?.endpoint ?? "",
    region: d?.region ?? "",
    bucket: d?.bucket ?? "",
    prefix: d?.prefix ?? "",
    access_key: d?.access_key ?? "",
    secret_key: "",
    host: d?.host ?? "",
    port: String(d?.port ?? 22),
    user: d?.user ?? "",
    private_key: "",
    public_key: d?.public_key ?? "",
    host_key: d?.host_key ?? "",
    confirmed: Boolean(d?.host_key),
    fingerprint: "",
  };
}

const FIELDS: Record<DestType, (keyof DestForm)[]> = {
  local: ["path"],
  s3: ["endpoint", "region", "bucket", "prefix", "access_key", "secret_key"],
  sftp: ["path", "host", "user", "private_key"],
};

/** Body of PUT destination / inline spec. Blank secrets are omitted (the stored one stays). */
export function destPayload(form: DestForm, retention: Record<string, number> = {}): Record<string, unknown> {
  const out: Record<string, unknown> = { type: form.type, retention };
  for (const key of FIELDS[form.type]) {
    const value = String(form[key]);
    const text = key === "private_key" ? value : value.trim();
    if (text.trim()) out[key] = text;
  }
  if (form.type === "sftp") {
    out.port = Number(form.port) || 22;
    if (form.confirmed) out.host_key = form.host_key;
    if (form.public_key) out.public_key = form.public_key;
  }
  return out;
}

/** The fields the server compares before reusing a stored secret. */
export function targetChanged(form: DestForm, stored: Destination): boolean {
  return (["type", "endpoint", "bucket", "host", "user"] as const).some(
    (k) => String(form[k]).trim() !== String(stored[k] ?? ""),
  );
}

export function destReady(form: DestForm, needsKey = false): boolean {
  if (form.type === "local") return Boolean(form.path.trim());
  if (form.type === "s3") return Boolean(form.bucket.trim());
  if (!form.host.trim() || !form.user.trim() || !form.confirmed || !form.host_key) return false;
  return !needsKey || Boolean(form.private_key.trim());
}

export const codeLabel = (code?: { tag?: string; commit?: string }): string =>
  code?.tag || code?.commit?.slice(0, 8) || "—";

/** After a restore the server restarts: done once it went down and came back.
 * The long fallback covers a restart too quick to be seen. */
export function restartDone(bootBefore: string, bootNow: string | undefined): boolean {
  return Boolean(bootNow) && bootNow !== bootBefore;
}
