# Satellite (Tauri 2 app) — architecture, security, and decisions

Implements the satellite side of the [`bridge-protocol.md`](bridge-protocol.md) contract (v1), the pending ops of
[`pending-ops.md`](pending-ops.md), and the LOCAL tools of [`tools-classification.md`](tools-classification.md).
Code: `satellite/` (Rust in `src-tauri/`, framework-less TypeScript/Vite frontend in `src/`). Build/usage: `satellite/README.md`.
Installing and operating on Linux servers (headless, systemd, profiles, updating): [`satellite-servers.md`](satellite-servers.md).

## 1. Architecture

```
                 ┌────────────── single process (Tauri 2) ───────────────┐
 gateway  ◄─wss──┤ bridge.rs ──► dispatch.rs ──► tools/{terminal,jobs,    │
 /relay/ws       │  (hello, backoff,  (idempotency,   fs,delegate,        │
                 │   heartbeat)        catalog,        credential,browser)│
                 │        ▲            confirmation)         │            │
                 │        └── core.rs (state, confirmations, output) ◄────┤
                 │   gui.rs (window, tray, notifications, deep link)      │
                 └────────────────────────────────────────────────────────┘
```

- `core.rs` does not depend on Tauri: `--headless` uses the same `Core`/bridge/tools (which is what the tests exercise).
- **Stateless** (bridge §10): no loop, schedule, or queue of its own. What exists locally is only a result cache
  (idempotency, memory), detached jobs (a consequence of contract §14), and `settings.json` (folders, preferences).
- Modules: `protocol` (frames/versions), `bridge` (WS), `dispatch` (one `tool_call`), `policy` (allowlist + confirmation
  rule), `redact` (secrets), `calls` (idempotency), `pairing`, `config` (settings + Keychain), `logx`.

## 2. Bridge

| Contract | Implementation |
|---|---|
| Outbound-only, `Authorization: Bearer <device token>` | `ws(s)://<server>/relay/ws`; TLS mandatory outside loopback (`config::normalize_server`) |
| Reconnect 1 s → 30 s with jitter | doubles up to 30 s, jitter ±25 %, resets after 10 s of stable connection |
| Heartbeat | `ping` every 20 s, `pong` within 10 s, 3 failures ⇒ drop and reconnect; latency = pong RTT (shown in the UI) |
| `hello` | `device_id`, `app_version`, `os`, `capabilities`, `supported_protocol_versions`, **live `jobs`** (§14) |
| Versions | `hello_ack.supported_protocol_versions` with no intersection or `app_version < min_app_version` ⇒ **Update required** state: nothing is executed (`upgrade_required`). Frame with unknown major ⇒ `error{protocol_mismatch}`; unknown type ⇒ no-op with a log warning |
| Idempotency (§6.2) | `calls.rs`: the same `call_id` never runs twice; a resend returns the **cached** result; undelivered results are resent after the next `hello_ack` |
| Catalog (§5) | tool outside the gateway's `catalog` (or not implemented) ⇒ `unknown_tool`. `pending_dequeue` waits for the `catalog` (or 5 s) before executing |
| `cancel` / timeout (§6.3) | cancel ⇒ kills the **tree** (SIGTERM to the group, 2 s, SIGKILL) ⇒ `cancelled`; overrun ⇒ `timeout`. Ceiling 3 600 000 ms |
| Long output (§6.4) | `tool_progress` with `chunk_b64` ≤ 256 KiB, monotonic `seq`, flush every 150 ms, heartbeat every 20 s; total > 1 MiB ⇒ frame with `output_ref` and a result with head+tail (32 KiB each) |
| Revocation | invalid token (401/403 on the handshake or on the `GET /relay/whoami` re-check every 60 s) ⇒ deletes the token from the Keychain and goes to **Not paired** |

## 3. Local confirmation (bridge §7)

`requires_confirmation = mutable AND (queued_offline OR parked > 120 s)`, implemented in `policy::needs_confirmation`.
Decisions:

1. **Effective mutability**: the catalog marks it; for `terminal_job` (only `start`) and `filesystem` (everything except read/list/stat)
   the satellite's per-`action` classification is the authority (§14). `mutable:true` of the others is never downgraded.
2. **Mutable `pending_dequeue` ops ALWAYS confirm** (the satellite does not trust `requires_confirmation:false`).
   “Always in this folder” does **not** waive them (the rule is objective; there is no “the client decides”).
3. **Strict local layer** (`confirm_live_mutable`, **on by default**): mutable live calls also ask for
   approval on the Mac — the satellite is the last barrier even if the worker/gateway are compromised. “Always in this
   folder” stores the folder in `trusted_dirs` and waives only **this** layer. Can be turned off in Settings.
4. The window shows the **literal command** (no summary/truncation), destination, and cwd; the native notification carries only a
   short, redacted version. No answer within 24 h ⇒ refusal. Refusing a parked op ⇒ `pending_ack{rejected}` (the gateway
   ends it with `rejected_by_device`); refusing a live one ⇒ `tool_result{rejected_by_device}`. It never falls back to the server (§13).
5. The chat also asks (worker approver): this is a deliberate double confirmation on the strict layer.

## 4. Tools

| Tool | Notes |
|---|---|
| `terminal` | `$SHELL -l -c <command>` (login shell: GUI apps do not inherit PATH). **cwd** resolved inside the allowed folders (no folder ⇒ error). Own process group. Streaming + timeout + cancel. *The command itself is not sandboxed*: control is confirmation + restricted initial cwd |
| `terminal_job` | `start/list/logs/stop` (§14). Process detached in its own group, output in `<data>/jobs/<id>.log`; index in `jobs/index.json` reattaches jobs after the app restarts (live process ⇒ `running`). `start` idempotent by `call_id` (= `op_id` in the queue). `logs` with a byte cursor, ≤ 64 KiB, without cutting UTF-8. Limit 8 jobs (`busy`). `job_not_found` for unknown |
| `filesystem` | `read/write/list/stat`; every path goes through `PathPolicy`: `~`, `..`, and **symlinks** are resolved before comparing against the canonicalized roots (a “sibling” prefix `/proj-evil` does not pass) |
| `agent_delegate` / `delegate_status` | CLIs configured in `settings.delegate_agents` (claude, codex, opencode by default). Template in argv, **the task is always ONE argument** (no shell interpolation). `wait:false` ⇒ detached job + `delegate_status` |
| `site_credentials` (`fill`) / `site_credential_fill` | secret only via ticket (§4.1). Other actions ⇒ explicit error (management is on the server) |
| `browser` | Chrome with a **dedicated profile** (`<data>/chrome-profile`), random debug port on 127.0.0.1, direct CDP over WebSocket. Actions: `status, navigate, read, click, type, close`. Other nexus browser actions ⇒ explicit error. `http/https` only |
| `page` | is **not** the satellite's (Chrome extension) ⇒ `unknown_tool` |

### 4.1 Credentials (bridge §8)

The gateway sends `tool_call` and then `credential_ticket{ticket, tool_call_id, domain}`. The satellite does
`POST /relay/credential/redeem {ticket, call_id, domain}` (device Bearer) and fills in the form of the **current page**
through the local CDP — only if its host is exactly the ticket's domain. The password is registered in the *redactor* (masked in
any log), and never goes to disk, UI event, result, or notification; the result only says which fields were filled.
The server now also issues a ticket for nexus's `site_credentials` (`action:"fill"` + `site`), normalizing the host.

## 5. Pairing and secrets

- Three paths: link (`nexusplatform://pair?server=…&code=…`, generated in Settings → Devices or on the chat card), manual field (server + code), headless CLI (`NEXUS_SATELLITE_CODE`).
- **The web asks for the password again** (reauth ticket, the same one used for Chrome and iPhone) and only then `POST /api/satellite/pair-code` generates a **10-min, single-use code** (8 characters, hash in the database, max. 3 active). The app exchanges it for a device token at `POST /satellite/pair` (no auth, with attempt limiting and a uniform `pair_code_invalid` error). The permanent token **never goes through a URL** and is issued only once; the first `hello` consumes the 15-min window and it becomes the reconnection credential.
- Server address: plain HTTP only on loopback and on the **tailnet** (`*.ts.net`, 100.64.0.0/10); everything else requires HTTPS.
- **The link never pairs on its own**: it opens the window with “Pair with *host*?” and requires a click — a malicious link on a page
  cannot point the satellite at an attacker's server (which would then run commands here).
- After the exchange, the app validates the token with `GET /relay/whoami` (Bearer), which returns `device_id`.
- **Short access + rotating refresh (Tier B).** The app asks for `refresh: true` at pairing and receives a 15-min *access* token (`NEXUS_SATELLITE_ACCESS_TTL_S`)
  and a 90-day *refresh* token (`NEXUS_SATELLITE_REFRESH_TTL_S`, **renewed on every rotation**: a server offline for weeks does not need re-pairing;
  beyond the deadline, it does). `POST /satellite/refresh` (`device_id` + `refresh_token`, no auth, own rate limit) returns a new pair and invalidates the previous one.
  The satellite renews 60 s before expiry, **one renewal at a time**, and stores the new pair **before** using it.
  Only a `401` from refresh undoes the pairing; network down/5xx/429 = try later (never unpairs because the server is unavailable).
  **Reuse**: presenting the *previous* refresh outside the grace window (60 s, for the response lost on the network) is treated as a cloned token and **revokes the
  device** (drops the WS). Access is only checked on the handshake: revoking still drops the live connection (`kick`). Old client (without `refresh`)
  keeps the permanent token; the database stores only hashes (`access_expires_at`, `refresh_hash`, `prev_refresh_hash`).
  Local credential = one string in the same `TokenStore` (JSON `{a,r,e}`; the old format, raw token, is still read).
- Token: Keychain (`keyring`, service `br.com.opex.nexus-platform.satellite`). Headless: memory only, unless `--keychain`.
- Logs are always redacted (`redact.rs`: Bearer, `password=`, `token`, `sk-…` keys, and registered exact secrets);
  tested in `tests/logging.rs`.

## 6. Tray and window

The window has a **fixed size** (640×600, no resizing or maximizing) and only the content scrolls, where it makes sense
(confirmations, activity, settings). After pairing, a **step-by-step flow** (5 screens: welcome, working
folder, confirmations, name/open at login, summary) asks for the settings with explanations; it is saved in
`settings.onboarded` and can be reopened in Settings → “Review the initial walkthrough”. The **first allowed
folder is the default** (cwd of commands without `cwd`); it can be changed with “make default”.

`TrayIconBuilder` with monochrome **template** icons (orbital ring): connected (ring + dot), disconnected (struck-through
ring), pending (dot + badge), paused (bars). Menu: status, Open window, Pause/Resume, Pending (N), Open
logs folder, Quit. Closing the window only hides it (and the app becomes “accessory”, with no Dock icon); `RunEvent::ExitRequested`
without a code is vetoed; `Reopen` reopens. Single instance (`single-instance`), start at login via LaunchAgent (`--hidden`).
UI in the Editorial style (web tokens: paper/ink, Newsreader, IBM Plex), light/dark following the system.

**Language (pt / en / es).** Rule: **account** language › **OS/webview** language › English (pt-BR→pt, es-MX→es, rest→en;
same rule and glossary as the web, `web/src/i18n/glossary.md`). The app reads `language` (`pt|en|es|null`) from `GET /relay/whoami` at
pairing and on every connection and stores it in `settings.json` (`account_lang`; `null` = follow the device). The server still
needs to include `language` in the `/relay/whoami` response — until it does, the app follows the OS. Frontend:
`satellite/src/i18n.ts` (dictionaries, `t()`, `data-i18n` in `index.html`); native (tray, notification, folder dialog,
errors and disconnect reasons): `src-tauri/src/i18n.rs`, which rebuilds the menu on every status event (including language
changes). Not translated: product name, device names, paths, commands, tool output, logs. Tests:
`npm test` (frontend) and `cargo test --lib i18n`.

**On-screen notices.** Cards in the top-right corner (`notices.rs` decides what is shown, `notice_window.rs` owns the
window and commands, `public/notices.html` renders text only) plus a “Notices” tab and, on macOS, the unread count next
to the tray icon. Switches live in `settings.json` under `notices` (all on for a Mac, only command confirmations
elsewhere); a disabled type is hidden, never read or approved. The window does not take focus, is excluded from screen
captures, and loses its answer buttons while desktop control is active (the command refuses too). “Open chat” opens
the browser, or the Nexus window in the standalone app.

## 7. Server changes (minimal)

- **New** `routes_satellite_app.py`: `GET /relay/version` (`min_app_version`, `latest_app_version`, `supported_protocol_versions`),
  `GET /relay/whoami`, `GET /api/satellite/download`, `GET /download/satellite/{file}` (from `<data_dir>/satellite-dist/`).
  `min_app_version` defaults to `0.1.0`, overridable via `NEXUS_PLATFORM_SATELLITE_MIN_VERSION`.
- `relay.py`: `min_app_version` in `hello_ack`; `error{upgrade_required}` when the hello's `app_version` is lower;
  `tool_progress` accepted (before, it fell into the “unknown frame” `print`, which could take the relay down); `terminal_job`
  goes to the satellite when a satellite is connected (before, it always went to the sandbox); credential ticket also for
  `site_credentials`/`fill`; `TOOL_MUTABILITY` gained `terminal_job`, `filesystem`, `site_credential_fill`.
- `app.py`: one `include_router`. Tests: `server/tests/test_satellite_app.py`.

## 8. Known limitations / next steps

- ~~Worker without `filesystem`/`terminal_job` stubs~~ — **resolved** (see §9).
- **Spill**: the satellite streams the chunks and the `output_ref`, but the gateway still **does not persist** `tool_progress` in the
  tool cache; today the full output only exists via chunks (discarded) — the final result carries head+tail.
- ~~Onboarding card without a download link~~ — **resolved** (§9).
- ~~Routing by originating device~~ — **resolved** (see §10).
- No signing/notarization or auto-update (only the minimum-version check); headless Linux: `satellite/scripts/install.sh` + CI `.github/workflows/satellite-linux.yml` (x86_64/aarch64, glibc ≥ 2.35; installer tested on Debian without systemd, the pairing/unit part has not yet been exercised on a real host); Windows not supported (the `terminal` tool uses `sh`).
- `browser`: minimal subset; `screenshot`, multiple tabs, and `evaluate` are left out on purpose.

## 9. Loose ends closed (worker + web) — decisions

**Worker / server**
- `filesystem` does not exist in core: the stub is born in `local_tools.register_filesystem_tool` (spec with `action`
  read|write|list|stat, `path`, `content`, `append`, `create_dirs`, `offset`, `max_bytes` — the real arguments of `tools/fs.rs`).
  No approval on the worker: write confirmation belongs to the satellite. Without a satellite, the call goes to the pending queue
  (`device_offline`), like `terminal` with "wait for my computer".
- `terminal_job` is registered when `terminal_job` is in `bridge_tools` **or** the group has sandbox jobs
  (`NEXUS_PLATFORM_TERMINAL_JOBS=1`). Destination decided by the gateway on every call: a connected satellite wins; otherwise sandbox
  (if the plan allows); otherwise 403 `terminal_jobs_not_enabled` (the message now mentions the satellite). **Decision:** a `start` with no
  destination is NOT parked in the queue (it would run hours later, without context); only `filesystem` and `terminal` park.
- Activation: `[workers] bridge_tools = "terminal,terminal_job,filesystem"` (no new code in the config — it is the existing list).
- `capabilities.bridge_tools_for_plan`: a plan with `can_satellite: false` loses `filesystem` and `terminal_job` (the latter only
  stays if the server sandbox offers it) in the worker's `NEXUS_PLATFORM_BRIDGE_TOOLS` — the tool disappears and the skills catalog
  says why (the `satellite` capability's reason now names the tools). The `satellite` capability is still
  announced only with an allowing plan + bridge on + satellite connected (unchanged). The gateway keeps refusing on every call.
- Mutability per action (`relay.tool_mutable`): `filesystem` read/list/stat and `terminal_job` list/logs are **non-mutable**
  (pending queue and `tool_call.mutable`); write/start/stop and an unknown action follow `TOOL_MUTABILITY` (mutable).
  The catalog (`catalog` frame) stays coarse (mutable) — the per-action decision belongs to the satellite.
- Devices: `GET /api/satellite/devices` (only the user's paired satellites) and `DELETE /api/satellite/devices/{id}`
  (404 for another user's device; revokes and drops the live WebSocket). `last_seen` is now updated on every
  relay connection/disconnection (before, only at pairing).

**Web**
- Onboarding card: "not connected" state, minimum/latest version (`/api/satellite/download`), download link per file
  (macOS) or a "installer not yet published" notice; when connecting with the card open, a confirmation appears for 6 s.
- Settings → **Devices** (name, connected/last seen, revoke with confirmation).
- `tool_progress` (`{tool, seq, stream, text}`) arrives through the turn **or** the `/chat/{sid}/events` channel; both apply
  `toolProgress.applyToolProgress` (dedupe by `seq`). The event carries no `call_id`: it goes to the last *running* step with the
  same name. Monospaced block with its own scroll following the end; collapsed it shows the tail (4,000 characters) and "show all"
  expands it (in-memory buffer limited to a 64 KiB tail). The final result (or the end of the turn) discards the block.
- Pure-logic test: `node --test web/tests/` (Node ≥ 22 strips types; the project has no UI runner).

**Still open:** persistence/spill of `tool_progress` on the gateway (full output beyond 64 KiB is not recoverable through the UI);
`tool_progress` is currently emitted only by the `terminal` path (the worker labels `tool: "terminal"`); jobs/`filesystem` do not stream.

## 10. Multiple satellites per user

A user can pair N computers (laptop, server, file server…). Each one is a `devices` row with
`kind='satellite'`:

- **Identity.** `device_id` (stable, internal) + `alias` (unique per user, lowercase slug; born from the computer's
  name at pairing and the user edits it in Settings → Devices) + free-form `tags` + `is_default`
  (at most one). `server` is reserved (= the gateway's sandbox). What the satellite declares in `hello`
  (`os`, `hostname`, `capabilities`, `allowed_roots`) is persisted on every connection; alias/tags/default are never
  overwritten by the client.
- **Target selection** (`RelayHub.resolve_target`). The agent passes `target` (alias or device_id) in `terminal`,
  `terminal_job`, `filesystem`, `browser`, `agent_delegate`, `delegate_status`, `site_credentials`. The gateway strips
  `target` from the args before talking to the satellite.
  1. `target` given → must belong to the user (another user's = `target_not_found`, indistinguishable from nonexistent);
     offline → `target_offline` (or queue, with `on_offline=park`). `target="server"` = sandbox (terminal/terminal_job only;
     without plan permission → 403, never falls back to the satellite).
  2. No `target`: none online → previous behavior (sandbox/queue); 1 online → that one; 2+ online → the default,
     if it is online, otherwise **`ambiguous_target`** (409) listing the aliases. Nothing is guessed.
- **Result.** `result.executed_on` gains `alias` and `device_id`; the worker treats switching computers as
  `destination_changed` (cwd/env/processes do not cross machines).
- **Offline queue.** `pending_ops.device_id` stores the destination; `dequeue` delivers to the right device (+ ops with no target, legacy).
- **Agent.** The `list_devices` tool (read-only, `GET /internal/bridge/devices`) returns alias, tags, os, hostname,
  online, default, tools, and allowed folders — never `device_id`/tokens. The prompt tells it to use `target` whenever
  there is more than one computer and to ask the user instead of trying another machine on its own.
- **Monitoring** (CPU/RAM/disk): no dedicated tool; the agent runs the OS command (`os` from `list_devices`) via `terminal`.
- **API.** `GET /api/satellite/devices` (rich list), `PATCH /api/satellite/devices/{id}` (`alias`, `tags`, `default`),
  `GET /api/satellite/onboarding` (+ `connected_count`).
- **Headless servers and monitoring** (details and zero-trust roadmap in `tasks`/plan):
  - `--headless` runs without a window. `--persist-token` stores the token in `<data-dir>/device-token.json` (0600) so it can restart
    on its own (systemd/launchd); without it (or `--keychain`) the token stays in memory only.
  - **Unattended mode** (`--unattended`, or the switch in Settings in the app): LIVE commands that change something run without
    confirming, always inside the allowed folders (requires at least one). Operations left in the **offline queue** are
    refused immediately (`rejected_by_device`), never executed. `--attended` turns it off. Only the owner, on the machine, turns it on/off.
  - **Profiles** (defined only on the machine, `--profile` or Settings): `interactive` (default: the owner confirms), `autonomous`
    (= unattended + command policy), and `observer` (= read-only). The `--unattended`/`--read-only` flags still apply.
  - **Command policy** of the autonomous profile: `<data-dir>/policy.json` (or `--policy FILE`, which makes it MANDATORY: if missing
    or invalid the satellite does not even start and, while running, refuses everything). With no file and no `--policy`, autonomous runs any
    command inside the folders (the app warns). The file is re-read on every call.
    ```json
    { "version": 1,
      "tools": ["terminal", "filesystem:read", "net_check"],
      "commands": { "allow": ["df -h", "systemctl status *", "docker ps **", "tail -n * /var/log/*"],
                    "deny":  ["docker ps -a"] },
      "limits": { "timeout_ms": 60000 } }
    ```
    Rules: literal token; `*` = one argument; trailing `**` = zero or more; token ending in `*` = prefix; `deny` wins.
    Omitted `tools` = terminal, terminal_job, filesystem, net_check, sys_check, delegate_status (browser, credentials, and `agent_delegate`
    must be listed). `filesystem:read` allows only read/list/stat. `limits.timeout_ms` caps the time the server asks for.
    **The command must be exactly what it looks like**: it refuses shell operators (`; & | < > ( ) { }`), `$`/backtick, glob and `~`
    outside quotes, `\`, line breaks, `VAR=x cmd`, `..` in an argument, program by relative path, and `env` in the call.
    `bash/sh/zsh/env/xargs/eval/exec/source/sudo/su/doas/pkexec` never pass, not even by rule. The refusal returns to the agent the list
    of what is allowed. Limit: an allowed executable in a folder where the agent can WRITE can be swapped (the app warns;
    hash-pinned scripts — A2 — close this).
  - **Hash-pinned scripts** (autonomous profile with policy): the agent can create a script (with `filesystem`) and run it
    by ABSOLUTE PATH, but only after the OWNER approves it on the machine. Approval covers the exact content (sha256) and the path:
    editing the file or copying it elsewhere invalidates it. **Approving = copying**: the reviewed content goes to
    `<data-dir>/approved/<sha256>` (0500) and execution uses that immutable copy, never the agent's file (no window between
    checking and executing). Flow: agent writes → tries to run → `script_not_approved` refusal (with the sha256 and the approval
    command) and the request appears in Settings → Agent scripts, with the content to review; edited after approval
    → `script_changed`. Owner CLI: `nexus-satellite --list-scripts`, `--approve-script PATH` (only SHOWS the content and hash,
    exit 3) and `--approve-script PATH --sha256 H [--script-args '*']` (approves only if the file still has that hash),
    `--revoke-script PATH|SHA`. `--script-args` limits the arguments (same syntax as the rules; default `**`). The approved script runs
    WITHOUT the allowlist (the owner reviewed it): treat the review as a code review. Audit: `decision` `pinned_script`,
    `refused_script_not_approved|changed|args|copy_broken` and `phase:"owner"` events (`script_approved`/`script_revoked`, `via` cli|ui).
    The satellite's data folder is **always denied** to the file tools, even inside an allowed folder. Limit: a
    command allowed by the policy that writes to disk as the same user could still forge approvals — use a
    dedicated user and a 0700 data folder.
  - **Read-only mode** (`--read-only` / `--read-write`, or Settings): accepts only `net_check`, `sys_check`, `delegate_status`,
    `filesystem` read/list/stat, and `terminal_job` list/logs; refuses the rest with `read_only_device` (local classification,
    ignores the server's `mutable`). Combines with unattended.
  - **`net_check`** (read-only): `ping` (host, count → `min_ms/avg_ms/max_ms/loss_percent`), `tcp` (host, port →
    `connect_ms`), `http` (url; one GET, ≤5 redirects, body ≤2 KB → `status`, `ttfb_ms`, `total_ms`, `redirects`, `final_url` and,
    on https, `tls_days_left`, `tls_not_after`, `tls_issuer`), and `dns` (host → `addresses`, `resolve_ms`), from THAT
    computer. `targets` (≤10; text — host, `host:port`, or URL depending on the action — or an object that overrides the args) runs the
    same action in parallel and returns `results` (table) + `ok`/`failed`. Unreachable comes back as `reachable:false`. The old
    fields (`latency_ms`, `packet_loss_pct`, `rtt_*_ms`) remain. An invalid/expired certificate shows up as a connection error.
  - **`sys_check`** (read-only, no shell; `sysinfo` crate, same JSON on macOS and Linux; also valid in read-only mode,
    in autonomous, and in the policy's `tools` list): `uptime` (`uptime_secs`, `boot_time`, `load_avg` 1m/5m/15m, `hostname`, `os`,
    `kernel`), `cpu` (`usage_percent`, `per_core`, `cores`; ~1 s sample), `memory` (`total/used/available_bytes`,
    `used_percent`, swap), `disk` (per mount: `mount`, `fs`, `total/used/available_bytes`, `used_percent`; ignores virtual
    filesystems; optional `path` picks the mount that contains it), `top` (`by`=cpu|memory, `limit`≤20: `name`, `pid`, `cpu_percent`
    [100 = one core], `memory_bytes`; NEVER command line or environment), and `all` (uptime+cpu+memory+disk). Every response carries
    `summary` (short text). Audit treats it like the other tools (decision `read`).
  - **Local audit** (`<data-dir>/audit.log`, JSONL, 0600, append-only, rotation 10 MB × 5): every call produces an `end`
    (decision, result, duration) and, when it is going to execute, a `start` before that (write-ahead — a crash midway leaves a trace).
    `decision`: `read`, `no_confirmation_required`, `unattended`, `approved`, `denied`, `refused_read_only`,
    `refused_unattended_queue`, `refused_policy`, `pinned_script`, `refused_script_*`, `refused_catalog`, `refused_upgrade`, `refused_audit_unavailable`. Redacted summary (secrets
    masked). In unattended mode, if the `start` cannot be written the call is **refused** (fail closed). It stays only on the
    machine (the server does not read it). Limit: anyone with write access to the disk can alter it; hash chaining is a future step.
  - The satellite reports `hello.mode {read_only, unattended}`; `list_devices` and the Devices screen show the badges.
Risks/pending items: (a) unattended mode is broad (any command in the folders), now with local audit but still without a command allowlist
policy (profiles/A' of the zero-trust plan); (b) the old satellite (without `hostname`/`allowed_roots` in hello) keeps
working, it just shows up with less metadata; (c) the dynamic catalog does not go in the prompt (cache): it comes from `list_devices`.

### 10.x Identity at pairing and profile in the list (phase 4)
- The invite (`POST /api/satellite/pair-code`) accepts `alias`, `tags`, and `make_default` (stored in `pairing_codes`); `/satellite/pair` applies them to the
  device. Reserved alias (`server`) = 400 and already in use = 409 **on the web**, not minutes later in the app. The **first** satellite becomes the default on its own;
  the following ones only with `make_default`.
- The `hello` already carried `mode.profile`; the server now persists it (`devices.profile`; old hello = deduced from read_only/unattended) and `GET
  /api/satellite/devices` / `list_devices` return `profile` and `refresh_expires_at` (the web warns <14 days before expiry: "pair again").
- `GET /relay/whoami` returns `alias`; the Mac app shows it (read-only — edited on the web) along with the effective profile and the credential type
  (`rotating` | `permanent` | `none`), via the `get_identity` command.

### 10.y Signed commands (Tier C)
The gateway signs every `tool_call` (live, parked in the queue, and delivered in `pending_dequeue`) with Ed25519; the satellite only executes what verifies.
- **Covers:** version, `kid`, THIS device's `device_id`, `call_id`, tool, `timeout_ms`, `mutable`, `iat`, `exp`, nonce, and the SHA-256 of the args.
  `sig.args` carries the canonical signed string; the app checks the signature over those bytes **and** that `parse(sig.args) == args` (two JSON
  serializers need not agree; there is a Python→Rust vector in `signing.rs`). Live `exp` = timeout + 2 min; parked ops are signed at `park` with `exp` = 24 h + 5 min
  (the ops database does not gain the power to forge); a parked op with no fixed destination (legacy) is signed on delivery.
- **Key:** `relay-signing.key` (seed, 0600) in the gateway's data folder. The public one goes in the `/satellite/pair` response (`server_key`) and the app **pins**
  it in `settings.json`. Previously paired satellite: `GET /satellite/server-key` (device Bearer) fetches it ONCE, only if there is no pin. **Changing a pin requires
  pairing again** (otherwise a compromised gateway would swap the key and defeat verification). Key rotation = re-pairing the fleet.
- **Anti-replay:** nonce seen until `exp` (`seen-nonces.jsonl`, 0600), persisted: a replay does not survive a restart. A verification failure does **not** spend the nonce.
- **Local mode** (owner's decision, never the server's): `auto` (default: requires it as soon as there is a pin; an old server without a key goes on as before), `--require-signed`
  (always requires; without a pin it refuses everything), `--allow-unsigned` (turns it off, with a warning). Refusal = `signature_invalid` error, audit `refused_signature` (no `start`).
- **Does not prove** the user wanted that command (that remains local confirmation/profile/policy) and does **not** protect against a gateway that holds the key.
  It protects against: tampering on the path (proxy/TLS terminated elsewhere), a modified parked-ops database, replay, a command meant for another machine.

Desktop control (screenshot, mouse, and keyboard): see [satellite-desktop.md](satellite-desktop.md).
