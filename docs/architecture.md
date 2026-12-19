# Implementation architecture — gateway, workers, transport, quota

Implementation contract (phase 1, with OS and quota rules built in). Architectural source: plan §2; this doc is the operational version. **MUST / MUST NOT / MAY** follow RFC 2119.

## Components

- **gateway (control plane)** — FastAPI: auth (login/JWT), invites, plans/quota, model/key registry (**sole owner of keys** — invariant #2), global skills, credentials (user/org scopes), server tools, backoffice API, relay hub (wss), worker supervisor, LLM proxy.
- **worker (per user)** — subprocess of the supervisor: imports the nexus loop with `HOME=USER_HOME`; registry per `tools-classification.md`; calls the LLM via the gateway proxy.
- **presence stub** — permanent per-user state in the gateway: pending queue, schedule, pending HITL. Survives worker eviction (invariant #6).
- **web/ and admin/** — separate sites (subdomains), same repo, protocol versioned together.

## Data model (SQLite, phase 1)

| table | contents |
|---|---|
| `users` | role `master\|user`, status, plan |
| `invites` | one-time token, expiry |
| `plans` | quota + flags (`can_create_skills`, model tiers, terminal/delegate) |
| `usage_events` | metering ledger (per LLM/tool call: tokens, model, user, cost) |
| `auth_sessions` | **revocable** login sessions — each request validates the JWT against it (`revoked_at`/`expires_at`) |
| `devices` | satellites/extensions: `device_id`, `last_seen`, scope, revocable |

Bootstrap: **first account = master**. Invites by copyable link (SMTP later; `[mail]` in the global config).

**Auth:** argon2 password; **15–30 min JWT**; revocation = invalidate the row in `auth_sessions`/`devices` — an offboarding or a lost laptop cuts access immediately (invariant #10).

**SQLite under concurrency:** WAL + `busy_timeout` + **a single serialized writer** (usage_events and the scheduler write via the gateway queue). Portable SQL — migrate to Postgres when scale demands it, without a painful rewrite.

## Worker lifecycle

- **On-demand:** the user's first request (or a schedule trigger, or a pending-item dequeue) wakes the worker; **idle eviction ~30 min**.
- **Single-flight lock per `user_id`:** simultaneous requests don't start two workers on the same HOME.
- **Distinct Unix UIDs** (gateway ≠ worker): LLM keys and the control plane's SQLite at `0600` stay inaccessible to the workers' UID (invariant #9). Every user path is validated with a **strict `realpath`** inside `USER_HOME` — path traversal via skill/attachment/extractor cannot read another user's home.
- **Gateway↔worker IPC: per-user UDS** `/run/nexus-platform/workers/<uid>.sock` — **never a dynamic TCP port**. Since the UIDs differ, a `0600` socket would give `EACCES`: use **`0660` with a dedicated group (`nexus-ipc`)** and a `0750` directory — **or** a socketpair/FD inherited at spawn. The gateway **NEVER runs as root**.
- **Ephemeral instance token** delivered at spawn, scoped to `user_id`, revoked on eviction. The gateway **NEVER** trusts `X-User-Id` from a header — metering must not be attributed to the wrong user.
- **Graceful drain:** eviction **NEVER** kills a worker with an active turn, an open SSE, or an in-flight `hitl_resume`. Drain timeout ⇒ reschedule the eviction.
- **Global worker cap + LRU eviction** (budget ~150–300 MB per worker).
- **HOME redirect:** `HOME=USER_HOME` makes all of nexus's state (vault, skills, sessions DB, config) live inside the user's home. nexus's paths stay the same — the seam is the **environment**, not the code (invariants #6 and #7).

## LLM proxy + quota (invariants #2 and #11)

- Workers **NEVER** see keys: they call the gateway proxy, which injects the provider key and meters.
- Metering per call ⇒ `usage_events`.
- **Quota model**: per-user **monthly** allowance (from the plan), split into **weekly gates** (`gate_weekly_pct`% of the allowance at the start of the week) and **resets** (up to N/month; releases `reset_release_pct`% of the monthly quota and recalculates the remaining weeks' gates; source `pool` — re-timing within the total — or `extra` — authorized overage). **Reserve BEFORE the call** and **reconcile at the end** — streaming only closes tokens at the end of the turn; two simultaneous sessions can't punch through the quota.
- Overrun ⇒ **`402` with `code: "quota_exceeded"`** — **never `429`** (LLM clients retry 429 automatically). The turn ends with a clean quota message in the middle of the loop.

## Single-user mode preserved

Gateway with 1 implicit user (no login) = the current nexus app. The local-first product stays intact (invariant #7); no scattered `if corporate` in nexus — seams land as features of their own in the nexus repo.

## Per-worker sandbox

When the host is Linux, the worker runs under a sandbox (bubblewrap/systemd). On macOS dev, isolation is UID + HOME + realpath.

## The 12 invariants (from plan §10 — do not regress)

1. **Terminal/filesystem/CDP/delegate never exist in the server's worker** — only on the connected satellite/host. Security by physical absence, not by a permission check.
2. **LLM keys and org credentials never leave the control plane.** Workers call via the gateway's LLM proxy.
3. **Answer-chokepoint:** `/respond` (and the future pending-item answer endpoint) accepts the answer and drives the resume server-side; no client implements a park state machine.
4. **A user skill = markdown; it only calls what is in the turn's registry.** Global skills = builtin/org tier, editable only by the master.
5. **Plan = quota + permission group** (skills, model tiers, `can_create_skills`/terminal/delegate flags).
6. **Worker per user, on-demand, HOME redirect; permanent presence stub** (queue/schedule/pending items survive the evicted worker).
7. **The nexus repo stays local-first** — seam changes land as features that benefit the solo product; no scattered `if corporate`.
8. Do not reintroduce workflows/broker/tunnel (nexus's current rules still hold in the worker).
9. **Gateway and workers: distinct Unix UIDs** — control plane keys/DB at `0600`; every user path validated with `realpath` inside `USER_HOME`.
10. **Every session/device is revocable in 1 click**: short JWT (15–30 min) + revocable `auth_sessions`/`devices` tables.
11. **Quota exceeded = `402 quota_exceeded` (non-retryable), never `429`**; budget checked before the call and reconciled in the ledger at the end.
12. **Versioned bridge** (`protocol_version` in every message); mutable pending items after a long park require local confirmation on the satellite; site credentials only via a single-use ticket bound to `tool_call_id` + exact domain.

## Implementation state × contract (verified in code on 2026-12-17)

This document is the **contract**. The deviations below were found while documenting the product; each must be closed in code or the contract must be revised.

| Contract | Code today | Where |
|---|---|---|
| 15–30 min JWT (invariant #10) | `jwt_ttl_minutes` default **5,256,000** (~10 years, commit `c07619b`, "session lasts until logout"). Revocation works because every request checks `auth_sessions`; revoking only the *device* (iOS/Chrome) blocks renewal, but the already-issued JWT stays valid until the session is revoked | `server/.../config.py`, `auth.py` |
| Distinct Unix UIDs gateway ≠ worker (invariant #9) | `Popen` without `user=`: the worker runs under the gateway's **same UID** | `server/.../supervisor.py` |
| UDS `0660`, group `nexus-ipc`, directory `0750` | Per-user UDS at `<data>/ipc/<user_id>.sock`, no explicit `chmod 0660` | `supervisor.py` |
| Workers never see keys (invariant #2) | The worker's environment starts from the gateway's `os.environ.copy()`: keys exported as an environment variable (`api_key_env`) reach the worker; granted credentials are decrypted into the worker's env | `spawn_env.py` |
| No workflows/broker/tunnel (invariant #8) | A workflows engine exists in `platform_core`, an owner decision recorded in `tasks/lessons.md` (YAML in the vault, cron/webhook/kanban/vault/flow/satellite/hook triggers) | `core/src/platform_core`, `core/skills/workflow-builder` |
| — | A single Fernet key (SHA-256 of `jwt_secret`) encrypts all secrets at rest | `server/.../` (`jwt_secret`) |
| — | `scripts/server-update.sh` checks `/health` by default; the gateway exposes `/healthz` (set `NEXUS_HEALTH_URL`) | `scripts/server-update.sh` |
| — | `DELETE /admin/devices/{id}` does not drop the satellite's live connection (the user endpoint `DELETE /api/satellite/devices/{id}` does) | `routes_admin.py` |
