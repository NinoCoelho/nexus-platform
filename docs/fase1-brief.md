# Execution brief — Phase 1 (repo `nexus-platform`)

Self-contained brief for the implementing agent. Scope = **this repo** (no changes to the `nexus` repo in this phase; a bug found there becomes its own PR in nexus). Contracts that govern here: [`architecture.md`](architecture.md) (12 invariants) and [`tools-classification.md`](tools-classification.md). Full plan: `~/.opencode/plan/nexus-multiuser-platform-plan.md` §5.

**MUST / MUST NOT / MAY** follow RFC 2119.

## Goal

Turn the skeleton into a working platform: **2 concurrent users** on the gateway, with total isolation and real quota — proven by an **automated smoke test**.

## Starting state

- Phase 0 ✅ in nexus: `/respond` chokepoint (`ccb51c2`, branch `fix/hitl-respond-chokepoint`).
- Skeleton ✅ (`edc4a93`): uv workspace resolves (nexus sibling editable), `/healthz` green, worker stub enforces the spawn env, web/admin build.

## What to do

### 1. Data + persistence

- SQLite at `<data>/platform.db` — **WAL**, `busy_timeout` ~5s, **a single serialized writer** (queue in the gateway). `<data>` = `$NEXUS_PLATFORM_HOME` (default `~/.nexus-platform` in dev; `/srv/nexus-platform` on the Linux deploy).
- Tables (portable SQL — nothing SQLite-specific beyond WAL; migrate to Postgres later without a rewrite):
  - `users` (id, unique email, password_hash, role `master|user`, status, plan_id, created_at)
  - `invites` (one-time token, email, plan_id, expires_at, used_at)
  - `plans` (name, **monthly quota + weekly gates + resets** — see §7, JSON flags `can_create_skills` etc. — **NULL quota = unlimited**, the product default)
  - `usage_events` (id, user_id, ts, kind `llm|tool`, model, input_tokens, output_tokens, cost_usd, session_id, call_ref)
  - `sessions` (id, user_id, token_hash, created_at, expires_at, revoked_at, user_agent)
  - `devices` (device_id, user_id, name, kind `satellite|extension|infra`, token_hash, last_seen, revoked_at) — created now, actually used in phase 2
- Idempotent migrations at boot (nexus's `_ensure_*_columns` pattern).

### 2. Auth

- **argon2** passwords (`argon2-cffi`); **short JWT, 15–30 min** (`pyjwt`), secret generated on first boot in `<data>/jwt_secret` (`0600`).
- JWT is validated against `sessions` (jti = session id; revocation = `revoked_at`). **A revoked session kills the token immediately**, even before it expires (invariant #10).
- Bootstrap: **first account = master**. With no users, the bootstrap route stays open; afterwards, accounts are created only via invite.
- Gateway middleware: `Authorization: Bearer <jwt>` for users; `Bearer <device token>` for satellite/extension (hash in `devices`); the worker uses the **ephemeral instance token** (§5). **Loopback without a token = implicit single-user mode** (current app preserved, invariant #7).
- Simple login rate limit (in memory, per IP+email).

### 3. Invites

- `POST /admin/invites` (master) generates a **copyable link** (`/accept?token=…`); accepting creates the account (role `user`, the invite's plan). SMTP comes later (§11 of the plan).

### 4. User homes

- `USER_HOME = <data>/users/<user_id>/` created on invite acceptance — it is the worker's `HOME`: nexus's vault, skills and sessions DB are born there.
- A **single** path helper: strict `realpath` inside `USER_HOME`, used by every route that touches a file (path traversal via attachment/skill is blocked by construction, invariant #9).

### 5. Worker supervisor

- Spawn: subprocess `python -m nexus_platform_worker` (same venv), env `NEXUS_USER_ID`, `NEXUS_USER_HOME`, `NEXUS_INSTANCE_TOKEN`, `NEXUS_GATEWAY_IPC`, `HOME=USER_HOME`.
- **Single-flight lock per `user_id`** — simultaneous requests don't start two workers on the same HOME.
- **Ephemeral instance token**: 32B random, hash kept only in gateway memory, scoped to `user_id`, revoked on eviction. **The gateway NEVER trusts `X-User-Id` from a header** — every worker→gateway call (LLM proxy, chat IPC) authenticates with this token (metering must not be attributed to the wrong user).
- **Gateway↔worker IPC**: socketpair **inherited at spawn** (default — works on macOS dev without groups) **or** UDS `/run/nexus-platform/workers/<uid>.sock` `0660` group `nexus-ipc` + dir `0750` (Linux deploy). ⚠️ On macOS dev, worker and gateway run under the **same UID** — a documented dev exception; in Linux production the UIDs **MUST** be distinct (invariant #9 holds per host, not per dev).
- **Idle eviction ~30 min** with **graceful drain**: do NOT evict with an active turn, an open SSE, or an in-flight `hitl_resume` (check ChatTurnRunner / the user's pending HITL items). Drain timeout 60s ⇒ reschedule.
- **Global cap** (config, default 16) + **LRU eviction** of the most idle.
- **Presence stub**: schedule, queue and pending items live in the gateway (DB), never in the worker (invariant #6).

### 6. Worker registry (phase 1, no bridge)

- The nexus registry **minus the LOCAL tools** (`terminal`, filesystem, `browser`, `page`, `site_credential_fill`, `agent_delegate`/`delegate_status`, `acp_call`) — **physical absence**, no stubs yet (proxy stubs only in phase 2).
- `MCP_SERVER_FORBIDDEN_TOOLS` is still never advertised.
- The smoke test MUST prove the absence (assert the registry against the LOCAL list in `tools-classification.md`).

### 7. LLM proxy + quota (invariants #2 and #11)

- The worker calls `POST /internal/llm/chat` (+ `/chat/stream`) with the instance token; the gateway injects the provider key (model/key registry **only in the gateway**, `0600`) and meters.
- **Metering**: one `usage_events` row per call (tokens from `done` + estimated cost via the model registry's pricing).
- **Quota model — monthly with weekly gates and resets** (owner decision, 2026-12):
  - **Monthly allowance per user** = `plans.quota_monthly_usd` (NULL = unlimited — no gates).
  - **Weekly gate**: at the start of each week (ISO, UTC) the gate is `gate_weekly_pct`% (default 25%) of the current allowance — it blocks bursts; the monthly cap remains the full allowance.
  - **Reset** (self-service, up to `plans.resets_per_month`/month; an admin can trigger one without consuming the user's allowance): releases `reset_release_pct`% (default 20%) **of the base monthly quota** at once. After a reset, the gates for the remaining weeks are **recalculated** — spread the remainder (allowance − consumed) across the remaining weeks; the current week's gate never falls below what has already been spent.
  - **`reset_source` per plan**: `pool` (default — fixed monthly total; the reset re-times consumption and future weeks shrink) or `extra` (allowance grows beyond the monthly amount — overage authorized by the plan).
  - **Per-call check**: reserve BEFORE (input estimate + output cap × model price) and reconcile in the ledger at the end; denied if `(week_spent + reserved + estimated > week_gate)` **or** `(month_spent + reserved + estimated > allowance)`.
  - State in `quota_state` (per user × month: current allowance, consumed, reserved, resets used, gates) + `quota_resets` ledger; reservations with TTL (~15 min).
- Overrun ⇒ **`402` + `{"code": "quota_exceeded"}`** (gate detail: `weekly`/`monthly`, + `resets_left` so the UI can offer a reset) — **NEVER `429`** (clients retry 429); the worker ends the turn with a clean quota message, without retrying.

### 8. Web chat

- The gateway's chat routes proxy to the user's worker via IPC (login → JWT → chat SSE).
- `web/`: minimal port of the nexus UI (login + chat) — enough for the smoke test and basic real use. `admin/`: accounts, invites, plans, session revocation.

### 9. Single-user mode preserved

Gateway with 1 implicit user, no login = current nexus behavior. No scattered `if corporate`.

## Test matrix — acceptance criteria (automated smoke test)

1. **Bootstrap + 2 concurrent users**: first account = master; 2 invites accepted; both chat **in parallel** (2 simultaneous workers, fake provider) — correct response for each.
2. **Isolation**: A cannot read B's sessions/vault/skills (API 403/404 + separate dirs); path traversal via attachment/skill denied (realpath).
3. **No local tools**: worker registry has none of the tools on the LOCAL list.
4. **Metering**: each call produces `usage_events` with the correct user; an internal call with only `X-User-Id` (no instance token) ⇒ 401.
5. **Quota**: plan with a small monthly quota + weekly gate; gate overrun ⇒ `402 quota_exceeded` with a clean end of turn and the gate detail; **no `429`**; two simultaneous sessions of the same user don't exceed it (reservation + reconciliation); a reset (within the plan's N) releases and recalculates the following weeks' gates; N exhausted ⇒ denied.
6. **Revocation**: revoking a session kills access immediately; revoking a device likewise (`devices` table already tested).
7. **Worker lifecycle**: on-demand spawn on the 1st message; idle eviction; **drain does not kill an active turn/SSE**; LRU respects the cap.
8. **Invites**: one-time token (2nd use fails), expiry honored.
9. `ruff check --select F,E` with no new violations; the whole new suite green.

## Out of scope (phases 2–5)

Bridge/satellite, org skills, remote extension + push + infra hosts, global KB/Entra ID/SharePoint, SMTP, Postgres, public deploy/HTTPS.
