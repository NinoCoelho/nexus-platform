# Tool Bridge Protocol — Remote Tool Bridge

**Status:** normative contract v1 (`protocol_version = 1`). Defined **before** any phase-2 implementation (plan §12.2). Worker, relay and satellite MUST NOT deviate from this document without updating it and `protocol_version`.

**MUST / MUST NOT / MAY** follow RFC 2119.

## 1. Purpose and scope

The bridge is the **single, direction-agnostic** mechanism by which the **worker** (server) executes tools whose resource lives on the **user's machine**: terminal, filesystem, browser/CDP, delegate (see `tools-classification.md`). The worker never registers these tools locally — they enter as *proxy stubs* that dispatch over the bridge (invariant #1: security by physical absence).

Parties:

- **worker** — originates `tool_call`.
- **gateway (relay hub)** — routes frames between workers and satellites; **does not interpret** args (blind transport, except for the routing/security fields defined here).
- **satellite** (Tauri 2; infra hosts in the future) — executes the tool and replies.
- **Chrome extension** (phase 4) — second local host for browser/page tools; **same protocol**.

## 2. Topology and transport

- The satellite **only connects outward**: `wss://<server>/relay/ws` with `Authorization: Bearer <device token>` (`devices` table, revocable in 1 click — invariant #10). No inbound port on the user's machine. In dev loopback, `ws://` is accepted.
- Reconnection: exponential backoff with jitter (1s → 30s). After `hello`, the gateway delivers `pending_dequeue` (see `pending-ops.md`).
- Frames are JSON, one per message. **Frame limit: 8 MiB** (gateway config); larger output MUST be spilled (§6.4).
- Heartbeat: `ping` from the satellite every 20s, `pong` within 10s, 3 failures ⇒ connection dead. Long operations **MUST** emit `tool_progress` at least every 30s (it is liveness of the *operation*, not just of the socket).

## 3. Versioning — `protocol_version`

**EVERY message carries `protocol_version` (integer, major-only).** Nothing is processed without it.

- Current: `1`.
- Within a major: only **additive** changes (optional fields, new message types). Receivers **MUST** ignore unknown fields and treat unknown message types as a no-op **with a logged warning** (including the type and the received `protocol_version`).
- **Never silent degradation:** if a frame requires semantics the receiver does not know within the current major, it **MUST** reply `error { code: "protocol_mismatch" }` and **MUST NOT** execute the affected operation. Failing loudly > guessing. The satellite has auto-update and **must not break silently** when the server updates.
- New major = breaking change. `hello_ack` carries `supported_protocol_versions: [...]`. With no intersection ⇒ the gateway marks the device `incompatible` in the admin and every `tool_call` fails with `protocol_mismatch` until the satellite updates. The rule is: **update, never misinterpret**.
- The gateway publishes `min_app_version` and `supported_protocol_versions` on an HTTP endpoint for the satellite's auto-update to query.

## 4. Envelope and frames

Envelope common to every frame:

| field | type | required |
|---|---|---|
| `protocol_version` | int | yes |
| `type` | string | yes |
| `msg_id` | uuid | yes (unique per sender) |
| `ts` | ISO-8601 UTC | yes |
| `in_reply_to` | uuid | in replies |

Frames (`protocol_version = 1`):

| frame | direction | own fields |
|---|---|---|
| `hello` | satellite→gateway | `device_id`, `app_version`, `os`, `capabilities: []` |
| `device_info` | satellite→gateway | same fields as `hello`, sent when the allowed folders or the mode change while connected; no answer, no queued operations. An older gateway ignores it |
| `hello_ack` | gateway→satellite | `supported_protocol_versions`, `min_app_version`, `pending_count`, `server_time` |
| `catalog` | gateway→satellite | `catalog_version`, `tools: [{name, schema, mutable, timeout_ms_default}]` — tools enabled for THIS device (source of truth: gateway) |
| `tool_call` | gateway→satellite | `call_id`, `tool`, `args`, `timeout_ms`, `mutable`, `ticket?` (§8) |
| `tool_progress` | satellite→gateway | `call_id`, `seq`, `chunk_b64?`, `output_ref?` |
| `tool_result` | satellite→gateway | `call_id`, `ok`, `result?`, `error?: {code, message, detail?}` |
| `cancel` | gateway→satellite | `call_id`, `reason` |
| `pending_dequeue` | gateway→satellite | `ops: [{op_id, call: <tool_call>, parked_at, requires_confirmation}]` |
| `pending_ack` | satellite→gateway | `op_id`, `decision: "executing" \| "rejected" \| "deferred"` |
| `ping` / `pong` | both | — |
| `error` | both | `code`, `message`, `in_reply_to?` — protocol error, not a tool error |

Example exchange:

```json
{"protocol_version": 1, "type": "tool_call", "msg_id": "…", "ts": "…",
 "call_id": "9f1c…", "tool": "terminal", "mutable": true,
 "args": {"command": "cargo test", "cwd": "~/proj"},
 "timeout_ms": 600000}
```

```json
{"protocol_version": 1, "type": "tool_result", "msg_id": "…", "ts": "…",
 "in_reply_to": "…", "call_id": "9f1c…", "ok": true,
 "result": {"exit_code": 0, "stdout_ref": "vault://.tool-cache/delegate-….md"}}
```

## 5. Tool catalog

- The gateway is the **source of truth** for the catalog: name, JSON schema of the args, mutability classification, default timeout — derived from `tools-classification.md` + plan/user permissions.
- Sent on connect (`catalog`) and re-sent when `catalog_version` changes (compared on reconnect).
- The satellite **MUST NOT** execute a tool outside the received catalog ⇒ `error { code: "unknown_tool" }`.

## 6. Lifecycle of a `tool_call`

### 6.1 States

`dispatched → running → (tool_progress…) → tool_result`, or terminal via `cancelled` / `timeout` / `device_offline` (⇒ park, see `pending-ops.md`).

### 6.2 Idempotency and retry

- `call_id` is unique; the satellite **MUST NOT** execute the same `call_id` twice (dedupe per execution session). On reconnect, the gateway resends in-flight calls with the **same** `call_id`.
- `tool_result` is delivered **exactly once**. If the socket dropped before delivery, the gateway re-requests with the same `call_id` and the satellite replies with the **cached** result (or `execution_failed` if it cannot reconstruct it) — **never re-executes**.

### 6.3 End-to-end timeout and cancellation

- `timeout_ms`: default 600000 (10 min), maximum 3600000. On expiry ⇒ the satellite kills the process and replies `tool_result { ok: false, error: { code: "timeout" } }`.
- **Stop in the web UI ⇒ end-to-end cancel:** gateway sends `cancel` ⇒ satellite kills the process tree ⇒ `tool_result { ok: false, code: "cancelled" }`. Cancelling a parked op removes it from the queue. The user is never left without a way to kill a local operation.

### 6.4 Long output (terminal/delegate)

- `tool_progress` with `chunk_b64` (≤ 256 KiB per chunk, monotonic `seq`) streams partial output.
- Total output > 1 MiB ⇒ **spill**: the satellite sends `output_ref`; the gateway writes it to the user's tool-cache and returns the `vault://…` pointer to the loop (same pointer contract as nexus's `agent_delegate`).
- The final `tool_result` payload obeys the same frame limit.

## 7. Mutability — local confirmation rule (normative, no gray area)

The catalog marks each tool as `mutable: true|false` (read/list/screenshot = `false`; terminal/write/delegate = `true`).

```
requires_confirmation = mutable AND (queued_with_satellite_offline OR parked_seconds > 120)
```

- If `requires_confirmation`, the satellite **MUST** show a local confirmation (whoever approves sees the exact command) before executing, replying `pending_ack { decision: "executing" }`. Refusal ⇒ `pending_ack { decision: "rejected" }` ⇒ the gateway ends the op with `error { code: "rejected_by_device" }` and notifies the user.
- Rationale: the machine's state may have changed (laptop closed for 8h) — automatically firing a mutating action on reconnect is risky. The rule is objective and **fixed here**; there is no "the client decides" version.
- Read-only: auto-dequeue on connect.

## 8. Site credentials — single-use ticket

**There is no generic credential-read endpoint for the satellite token. Ever.**

Flow:

1. A tool that needs login (e.g. `site_credential_fill { site, ticket: "<ref>" }`) arrives in the `tool_call` with a ticket placeholder.
2. The gateway issues a `credential_ticket`: bound to the **`tool_call_id` and the exact domain** of the operation, `expires_at = now + 30s`, **single-use**.
3. The satellite redeems the ticket: `POST /relay/credential/redeem` (Bearer device token) ⇒ `{ username, password }`.
4. It uses it on the page and **discards** it: nothing persists locally (no disk, no log, no telemetry).
5. Repeated redeem, expired ticket or mismatched domain ⇒ `403`, audited.

Secrets reach **only** the executing satellite, via ticket — never in prompts, transcripts, web/iOS clients or logs. `user`/`org` scopes are resolved server-side; `org` credentials are never exposed to the client by listing (invariants #2 and #12).

## 9. Satellite pending ops

Full contract in `pending-ops.md`. Summary: local tool with the satellite offline ⇒ park (phase-0 HITL machinery) in the presence stub's queue; `pending_dequeue` on connect; routing by `device_id`; expires after ~24h with a notification.

## 10. Security

- Outbound-only (wss), revocable device token, TLS required outside loopback.
- **Stateless** satellite: no loop of its own, no schedule, no local queue — split-brain impossible by construction. Live state lives in the gateway's presence stub (invariant #6).
- A device's ops only reach the owning device (`device_id`).
- The gateway relay does not interpret tool args (blind transport).

## 11. Error codes

| code | meaning | retryable by the worker? |
|---|---|---|
| `protocol_mismatch` | unsupported major / unknown semantics in the current major | no — requires an update |
| `upgrade_required` | `app_version` < `min_app_version` | no |
| `unknown_tool` | tool outside the device's catalog | no |
| `device_offline` | device not connected at dispatch | n/a — becomes park (`pending-ops.md`) |
| `timeout` | `timeout_ms` exceeded | loop's decision |
| `cancelled` | end-to-end cancel | no |
| `rejected_by_device` | user refused the local mutating confirmation | no |
| `execution_failed` | the tool ran and failed | loop's decision |
| `output_too_large` | violated the limit with no spill possible | no |
| `credential_denied` | invalid/expired ticket/mismatched domain | no |
| `internal` | unclassified error | loop's decision |

## 13. Server device (terminal in the sandbox)

Controlled exception to the rule "terminal only on the satellite": for plans with
`can_server_terminal`, **with no satellite connected**, the gateway runs `terminal`
in a per-user container (see `docs/server-terminal.md`). The worker does not change: it keeps
calling `POST /internal/bridge/dispatch`.

- A connected satellite **always** wins. Without the plan flag, normal behavior applies
  (`device_offline` + pending queue).
- The gateway replies **409 `confirmation_required`** (`destination: "server"`,
  `command`, `cwd`, `options`, `device_name`). `options` is `["server","wait","cancel"]`
  if the user has a paired (offline) computer and `["server","cancel"]` otherwise. The worker asks in the chat and: *server* ⇒ resends with
  `confirmed: true`; *wait* ⇒ resends with `on_offline: "park"` (normal behavior:
  `device_offline` + queue); *cancel* ⇒ does not resend. `confirmed` and
  `on_offline` go in the dispatch **body** (never in `args`).
- **A refusal on the satellite never falls back to the server:** routing only considers the
  sandbox when NO satellite is connected.
- The worker annotates the destination of each result (`executed_on`) and, if it changed
  relative to the conversation's previous command, adds `destination_changed`.
- `args.env` is ignored on the server (secrets do not enter the sandbox); `cwd`
  outside `/workspace` → 400 `cwd_outside_sandbox`.
- The result includes `executed_on {kind: "server", sandbox: true, os, cwd, network}`, with `network` ∈ `"none" | "filtered" | "open"` (filtered network = only the domains in the group's list).
- Errors: 503 `server_terminal_unavailable`, 429 `busy`, 400 `cwd_outside_sandbox`.

## 14. Reattachable jobs (contract — satellite and server device)

Long-running services (dev server, watcher) cannot depend on the turn's socket or on
the satellite's connection. The contract is the same for the satellite and for the
server sandbox (which already implements it as the `terminal_job` tool):

- **`terminal_job` tool** (`mutable: true` only on `start`), `args.action` ∈
  `start | list | logs | stop`.
  - `start {command, cwd?}` ⇒ `{job_id, state: "running", …}`; confirmation as in
    `terminal` (local on the satellite, in the chat on the server).
  - `list` ⇒ `{jobs: [{job_id, state, exit_code, command, cwd, running_s}]}`;
    `state` ∈ `running | finished | stopped`.
  - `logs {job_id, since?, max_bytes?}` ⇒ `{output, next_since, state, exit_code}`;
    `since` is a **byte cursor** into the log (idempotent: repeating returns the same
    slice); `max_bytes` ≤ 64 KiB.
  - `stop {job_id}` ⇒ kills the process tree; `state: "stopped"`.
- **`job_id` is stable** and belongs to the user: another user gets `job_not_found`
  (404) — never "forbidden", so as not to reveal existence.
- **Detached from the turn:** the job survives `cancel`, Stop in the UI, a new conversation
  and (on the satellite) the WebSocket dropping and coming back. The bridge `cancel` (§6.3) cancels
  the `terminal_job` call, **not** the job.
- **Satellite, `hello`:** the `hello` frame MAY carry `jobs: [{job_id, state,
  started_at}]` for the jobs still alive on that device; the gateway reconciles with
  what it knows (orphans become the user's `list`) instead of re-executing. A job that
  the gateway expected and `hello` does not list becomes `state: "unknown"`.
- **Idempotency:** a repeated `start` with the same `op_id` (redelivery from the pending
  queue) returns the already-created `job_id` instead of starting another.
- **Limits** (per plan): concurrent jobs, maximum duration (the wrapper's `timeout`),
  log retention. Exceeding the job limit ⇒ `busy` (429).
- **Security:** the job's command goes through the process's environment variable, never
  interpolated into the wrapper's shell; the log is read by the device/container itself,
  not by whoever hosts the file.

## 12. Evolution

- New tool: catalog + schema only — no protocol change.
- New optional field: minor within major 1 (update this doc, bump the doc version).
- New frame or new semantics on an existing frame: minor if additive and safely ignorable; otherwise, **major**.
- A major bump requires: an update to this doc + the versions endpoint + an aligned satellite release (auto-update before enabling on the gateway).

## 15. Additive extensions implemented by the Tauri satellite (minor, still `protocol_version = 1`)

All ignorable by older receivers (§3). Details in `docs/satellite.md`.

- `hello` MAY carry `supported_protocol_versions: [...]` and `capabilities` with the names of the tools the app implements.
- `hello_ack.min_app_version` is sent; if the `hello`'s `app_version` is lower than it ⇒ the gateway sends `error { code: "upgrade_required" }`
  and the satellite refuses to execute ("update required" state).
- `tool_progress` MAY carry `heartbeat: true` (operation liveness, no chunk) and, when closing an output > 1 MiB,
  `output_ref`, `total_bytes`, `streamed_bytes`. The gateway MAY ignore the chunks; the `tool_result` is always self-sufficient.
- `credential_ticket { ticket, tool_call_id, domain, expires_at }` (gateway→satellite) follows the site-login `tool_call`
  (§8); `domain` is the normalized host. Redeem: `POST /relay/credential/redeem { ticket, call_id, domain }`.
- Satellite tools: `terminal`, `terminal_job`, `filesystem {action: read|write|list|stat, path, …}`, `agent_delegate`,
  `delegate_status`, `site_credentials`/`site_credential_fill`, `browser`. `page` belongs to the extension.
- HTTP: `GET /relay/version` (public) and `GET /relay/whoami` (device Bearer; 401 ⇒ revoked) — §3, last item.
- Notices (gateway→satellite), views of the user's unread inbox; a satellite that does not know them ignores them.
  `notice { item, unread }`; `notice_sync { items, unread }` right after connecting, only when something is unread
  (the satellite clears its list on `hello_ack`); `notice_read { ids, unread }`; `notice_resolved { ids, unread }`
  (a question was answered or expired). `item` = `{ id, kind, title, body, ref, created_at }`; `kind` is
  `bot_message`, `bot_failure`, `hitl`, `alarm` or a team kind; `ref` may carry `session_id`, `request_id`, `run_id`,
  `form`, `choices`, `bot`, `expires_at` (never form fields). Title and body are untrusted text.
  The satellite answers over HTTP with its device token: `POST /api/chat/{sid}/respond`,
  `POST /api/workflows/runs/{id}/resume`, `POST /api/inbox/read`.
