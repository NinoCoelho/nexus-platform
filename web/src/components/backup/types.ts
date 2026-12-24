// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Shapes of /admin/backup/* and /auth/restore/* (server: routes_backup.py). */

export type DestType = "local" | "s3" | "sftp";

export interface Destination {
  id: string;
  type: DestType;
  path?: string;
  endpoint?: string;
  region?: string;
  bucket?: string;
  prefix?: string;
  access_key?: string;
  host?: string;
  port?: number;
  user?: string;
  host_key?: string;
  public_key?: string;
  retention?: Record<string, number>;
  has_secret_key: boolean;
  has_private_key: boolean;
}

export interface Schedule {
  enabled: boolean;
  frequency: "hours" | "daily" | "weekly" | "monthly";
  every_hours: number;
  time: string;
  weekday: number;
  day: number;
  timezone: string;
  destinations: string[];
}

export interface RestoreReport {
  ok: boolean;
  error?: string;
  warnings?: string[];
  backup_id?: string;
  restored_at?: string;
  previous?: string;
}

export interface Overview {
  instance_id: string;
  instance_name: string;
  include_models: boolean;
  kit_created_at: string;
  destinations: Destination[];
  schedule: Partial<Schedule>;
  state: {
    last_attempt_at?: string;
    last_success_at?: string;
    last_error?: string;
    alerts?: string[];
  };
  next_run_at: string | null;
  stale: boolean;
  timer_active: boolean;
  schedulers_paused: boolean;
  last_restore: RestoreReport | null;
}

export interface Backup {
  backup_id: string;
  created_at: string;
  created_by?: string;
  trigger?: string;
  instance: { id: string; name: string; public_url?: string; hostname?: string; os?: string; home?: string };
  code?: { tag?: string; commit?: string };
  size: number;
  size_on_destination: number;
  sha256?: string;
  counts?: { users?: number; files?: number };
  include_models?: boolean;
  warnings?: string[];
  pinned: boolean;
  corrupt: boolean;
}

export interface History {
  backups: Backup[];
  used_bytes: number;
  estimated_next_bytes: number | null;
  max_bytes: number | null;
  would_delete: { backup_id: string; reason: string }[];
}

export interface RetentionPreview {
  delete: { backup_id: string; created_at: string; reason: string }[];
  used_bytes: number;
  over_budget: boolean;
}

export interface CheckResult {
  backup: Backup;
  warnings: string[];
  differences: { home: (string | null)[]; public_url: (string | null)[]; os: string | null };
}

export interface Job {
  id?: string;
  kind?: string;
  state?: "running" | "done" | "failed";
  step?: string;
  value?: number;
  error?: string;
  result?: unknown;
}
