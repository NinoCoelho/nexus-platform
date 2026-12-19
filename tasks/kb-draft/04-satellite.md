## satellite overview and bridge architecture

The satellite is a small app/daemon (`nexus-satellite`, Tauri 2 + Rust, code in `satellite/`) that runs on the user's own computer or server and executes the agent's local tools there: terminal, files, long jobs, network/system checks, browser. It opens ONE outbound connection `ws(s)://<gateway>/relay/ws` (header `Authorization: Bearer <device token>`); it listens on no port (exception: optional hooks HTTP receiver, off by default).
Path of a call: agent (worker stub) -> gateway `POST /internal/bridge/dispatch` -> relay hub -> WebSocket -> satellite. The gateway signs each `tool_call` (Ed25519), picks the device (see multiple computers), the satellite checks signature, catalog, profile, policy, confirmation and runs it. The satellite is stateless: no loop/schedule/queue of its own (only result cache, detached jobs, settings.json).
Protocol: `protocol_version = 1` (every frame carries it). Frames: hello, hello_ack, catalog, tool_call, tool_progress, tool_result, cancel, pending_dequeue, pending_ack, ping/pong, error, hook_event/hook_ack. Reconnect backoff 1 s -> 30 s (+-25 % jitter), ping every 20 s, pong within 10 s, 3 failures = reconnect. Frame limit 8 MiB; output > 1 MiB spills (head+tail 32 KiB each in the result).
Enabling it on the server (admin):
- `platform.toml`: `[workers] bridge_tools = "terminal,terminal_job,filesystem,net_check,sys_check"` (comma-separated string, default empty = bridge off).
- A tool NOT in `bridge_tools` is not registered in the worker (physical absence) and not in the catalog sent to the satellite (satellite answers `unknown_tool`).
- `list_devices` (read-only; alias, tags, os, hostname, online, default, tools, allowed folders; never device_id/tokens) is registered AUTOMATICALLY when `bridge_tools` contains any of `terminal, filesystem, browser, net_check, sys_check, desktop_observe, desktop_act`. `terminal_job` alone does not register it.
- Changing `bridge_tools` requires restarting the gateway (`scripts/nexus.sh restart`; the worker env `NEXUS_PLATFORM_BRIDGE_TOOLS` is fixed at spawn) AND a new chat so the agent sees the new tool list.
- Group flag `can_satellite` (absent = allowed, `false` = blocked). Empty `bridge_tools` or `can_satellite:false` makes `POST /api/satellite/pair-code` return 403 `satellite_not_enabled`; the gateway also refuses calls with 403 `satellite_not_enabled`; refresh fails `refresh_invalid`.
- `can_satellite:false` also removes `filesystem`, `net_check`, `sys_check` (and `terminal_job` unless the server sandbox offers it) from the worker; `terminal`/`browser` stay registered but the gateway refuses.
- `terminal` with no satellite online falls back to the server sandbox only if the group has `can_server_terminal`; otherwise the op is parked (`device_offline`).
Docs: `docs/satellite.md`, `docs/satellite-servers.md`, `docs/bridge-protocol.md`.
Keywords: satellite, bridge, relay, /relay/ws, bridge_tools, platform.toml, workers, list_devices, can_satellite, satellite_not_enabled, protocol_version, restart, new chat, tool stub, satélite, ponte, ferramentas locais, reiniciar gateway, novo chat, computador do usuário

## satellite install and pairing on mac, linux and windows

### Pairing code flow (all platforms)
1. Web: Settings -> Devices -> "Connect computer". The web asks for the PASSWORD again (reauth ticket), then `POST /api/satellite/pair-code` returns a code `XXXX-XXXX` (8 chars, single use, valid 10 min, max 3 active per user, only its hash is stored). The invite may carry `alias`, `tags`, `make_default` (reserved alias `server` = 400, duplicate = 409).
2. App exchanges the code at `POST /satellite/pair` (no auth). Errors are uniform `pair_code_invalid` (400); rate limit 5 attempts/min per IP and 40 global -> 429 `pair_rate_limited`.
3. Tokens: 15-min access token (`NEXUS_SATELLITE_ACCESS_TTL_S`=900) + 90-day rotating refresh (`NEXUS_SATELLITE_REFRESH_TTL_S`=7776000, renewed on each rotation; grace `NEXUS_SATELLITE_REFRESH_GRACE_S`=60). `POST /satellite/refresh`: only 401 unpairs; network/5xx/429 = retry later.
4. The gateway Ed25519 public key (`server_key`) is PINNED in settings.json at pairing; changing it requires re-pairing.
5. Server address: plain HTTP allowed only for loopback and tailnet (`*.ts.net`, 100.64.0.0/10); else HTTPS (`TLS obrigatório fora de loopback: use https://`). Invite host comes from `[server] public_url` / `NEXUS_PLATFORM_PUBLIC_URL`.

### macOS (desktop app)
- Download the DMG (`Nexus-Satelite_<ver>_aarch64.dmg`, Apple Silicon only listed) from the Devices card (`GET /api/satellite/download`, `/download/satellite/<file>`). Local builds are ad-hoc signed: Gatekeeper may block on other Macs; no notarization/auto-update.
- Open app -> link `nexusplatform://pair?server=...&code=...` shows "Pair with <host>?" and requires a click (never pairs by itself); or type server + code. Then a 5-step wizard (welcome, working folder, confirmations, name/open at login, summary).
- Token in the Keychain (service `br.com.opex.nexus-platform.satellite`). Start at login = LaunchAgent (`--hidden`). Window closes to tray; Quit from the tray menu.
- Desktop tools need macOS Accessibility (input) and Screen Recording permissions (Settings opens the Privacy panes).

### Linux (headless servers)
One-liner (as root, ~10 min code): `curl -fsSL http://GW:18900/download/satellite/install.sh | sudo sh -s -- --server http://GW:18900 --code XXXX-XXXX`; code can go via env `NEXUS_SATELLITE_CODE`.
- Flags: `--profile observer|interactive|autonomous` (default observer; `edge` NOT accepted), `--allow-dir DIR` (repeatable), `--policy FILE`, `--user NAME`, `--groups g1,g2`, `--version X.Y.Z`, `--from URL --sha256 HEX`, `--no-service`, `--uninstall [--purge]` (does not revoke the device).
- Does: SHA-256 check, binary to `/usr/local/bin/nexus-satellite`, user `nexus-satellite` (shell /bin/bash, home/data `/var/lib/nexus-satellite` 0700), pairs, writes `/etc/systemd/system/nexus-satellite.service` (`ExecStart=... --headless --data-dir /var/lib/nexus-satellite --persist-token --profile observer`, `Restart=always`, `RestartSec=5`, `NoNewPrivileges=yes`, `NEXUS_SATELLITE_STDERR=1`).
- Needs x86_64 or aarch64, glibc >= 2.35 (built on Ubuntu 22.04), `curl tar sha256sum`, systemd (else `--no-service`). The Linux binary is pure CLI (no GTK/WebKit).
- RE-RUNNING install.sh rewrites the unit and resets the profile to observer unless you repeat `--profile/--allow-dir/--policy`. Put customizations (`--require-signed`, etc.) in a drop-in: `systemctl edit nexus-satellite`.
- Without systemd: pair manually `sudo -u nexus-satellite env NEXUS_SATELLITE_CODE=... nexus-satellite --headless --server URL --data-dir DIR --persist-token --profile observer`. User units / extra hardening: (unverified).

### Windows
No Windows release exists: CI `satellite-desktop-check` only compiles/tests the GUI build on windows-latest, `satellite-linux` and `publish.sh` produce only Linux tar.gz + Mac DMG; the `terminal` tool uses a POSIX shell (`$SHELL -l -c`, fallback /bin/bash or /bin/sh). Treat Windows as NOT supported/untested for end users. Docs disagree (see divergences).

### Revoking
Settings -> Devices -> Revoke (`DELETE /api/satellite/devices/<id>`): gateway closes the WebSocket with code 4401; the satellite deletes its token and goes to "Not paired". A headless service keeps running idle (systemd does not restart it); re-pair with a new code. Reusing an OLD refresh token outside the 60 s grace is treated as a cloned token and REVOKES the device: never clone a VM/disk or copy `device-token.json` after pairing.
Keywords: pair, pairing code, XXXX-XXXX, install.sh, systemd, nexus-satellite user, DMG, Keychain, LaunchAgent, Windows, Linux one-liner, revoke, 4401, refresh token, pair_rate_limited, pair_code_invalid, pareamento, instalar satélite, código de pareamento, revogar dispositivo, servidor Linux, Mac

## satellite profiles, settings.json, cli flags and env vars

### Profiles (set only on the machine by its owner; the server cannot change them)
- `interactive` (default on desktop; = `--attended --read-write`): the owner confirms anything that changes state. On a headless server nobody answers (24 h then refusal).
- `autonomous` (= `--unattended`): runs live mutable calls without asking, only inside allowed folders and the command policy; REQUIRES at least one `--allow-dir` (else exit 2). Offline-queue ops are refused `rejected_by_device`.
- `observer` (= `--read-only`): only file read/list/stat, `net_check`, `sys_check`, `delegate_status`, `terminal_job` list/logs; everything else -> `read_only_device`. Installer default on servers.
- `edge` (read_only + edge): internet-exposed machine that only receives hooks; advertises zero tools, refuses all with `edge_device`. Takes precedence. Not accepted by install.sh; once saved in settings.json a different `--profile` does not clear it (edit `"edge": false` with the service stopped).
- Effective profile reported in `hello.mode`: edge > observer (if read_only) > autonomous > interactive; shown as badges in Devices.

### Headless flags (`nexus-satellite --headless ...`; there is NO `--help`)
`--server URL`, `--code CODE`, `--data-dir DIR`, `--persist-token` (token in `<data-dir>/device-token.json` 0600; REQUIRED to survive restarts), `--keychain` (cannot combine with persist-token, exit 2), `--profile P`, `--read-only/--read-write`, `--unattended/--attended`, `--allow-dir DIR` (repeatable, replaces saved list), `--policy FILE`, `--require-signed | --allow-unsigned | --signed-auto` (default auto), `--no-confirm-live`, `--auto-approve` (tests only, never on a server). Other commands: `--version|-V`, `hook send|list|secret`, `sensor list|check`, `--list-scripts`, `--approve-script`, `--revoke-script`.

### settings.json keys (defaults; no secrets inside)
`server`, `device_id`, `device_name`, `allowed_dirs` [] (first = default cwd), `trusted_dirs` [], `confirm_live_mutable` true, `unattended` false, `read_only` false, `edge` false, `policy_path` "", `device_alias`, `server_key` (pinned), `signed` "auto" (auto|required|off), `autostart` false, `paused` false, `account_lang`, `chrome_path` "", `delegate_agents` (`claude -p {task}`, `codex exec {task}`, `opencode run {task}`), `max_concurrent_calls` 8 (NOT read by code), `onboarded` false. Startup flags are saved and reapplied next start.

### Env vars
`NEXUS_SATELLITE_CODE` (pair code), `NEXUS_SATELLITE_DATA_DIR`, `NEXUS_SATELLITE_STDERR` (log also to stderr), `NEXUS_SATELLITE_CHROME_HEADLESS` (browser `--headless=new`), `NEXUS_SATELLITE_AUTH_RECHECK_SECS` (60, tests), `SHELL` (terminal shell; empty/nologin falls back to /bin/zsh on macOS, /bin/bash then /bin/sh on Linux).

### Data dir
macOS `~/Library/Application Support/br.com.opex.nexus-platform.satellite/`; Linux default `$XDG_DATA_HOME/nexus-satellite` or `~/.local/share/nexus-satellite`; installer service `/var/lib/nexus-satellite`. Contents: `settings.json`, `device-token.json` (if --persist-token), `logs/satellite.log(.1)`, `audit.log(.1-.5)`, `policy.json`, `scripts.json`, `approved/`, `jobs/`, `sensors.json`, `hooks/`, `chrome-profile/`. The data dir is always denied to the agent's file tools.
Keywords: profile, interactive, autonomous, observer, edge, read_only_device, edge_device, settings.json, --headless, --persist-token, --allow-dir, --profile, NEXUS_SATELLITE_DATA_DIR, data dir, perfil, somente leitura, autônomo, configurações do satélite, pasta de dados, flags

## satellite safety confirmation policy audit and signed commands

### Confirmation rules
- Bridge rule: `requires_confirmation = mutable AND (queued_offline OR parked > 120 s)`; the satellite never trusts `requires_confirmation:false` for a mutable `pending_dequeue` op (always confirms; "always in this folder" does not waive it). In relay.py the parked-op value is effectively always true for mutable ops.
- Effective mutability is decided locally per action: `filesystem` read/list/stat and `terminal_job` list/logs are non-mutable; write/start/stop and unknown actions are mutable. Server `mutable:true` is never downgraded.
- `confirm_live_mutable` (default true): even LIVE mutable calls ask on the machine. "Always in this folder" stores the folder in `trusted_dirs` and waives ONLY this strict layer. Turn off with `--no-confirm-live` or Settings.
- The window shows the literal command, destination and cwd. No answer in 24 h = refusal. Refusing a parked op -> `pending_ack{rejected}` -> `rejected_by_device`; refusing live -> `tool_result{rejected_by_device}`. A refusal never falls back to the server. The chat also asks (worker approver): deliberate double confirmation.
- Desktop control (`desktop_observe`/`desktop_act`) needs `can_desktop` (default off), its own local session confirmation (15 min), vision model; refused unattended (`desktop_requires_presence`).

### policy.json (autonomous profile only)
`<data-dir>/policy.json` or `--policy FILE`. With `--policy` the file is MANDATORY (missing/invalid = refuses everything, exit 2 at start); without the flag and no file = any command inside the folders (warning `AVISO política:`). Re-read on every call.
```json
{ "version": 1, "tools": ["terminal","filesystem:read","net_check"],
  "commands": { "allow": ["df -h","systemctl status *","docker ps **"], "deny": ["docker ps -a"] },
  "limits": { "timeout_ms": 60000 } }
```
Rules: literal token; `*` = one argument; trailing `**` = zero or more; token ending in `*` = prefix; `deny` wins. Omitted `tools` = terminal, terminal_job, filesystem, net_check, sys_check, delegate_status (browser, credentials, agent_delegate must be listed). Refused always: `; & | < > ( ) { }`, `$`, backtick, glob/`~` outside quotes, `\`, newlines, `VAR=x cmd`, `..` in args, relative program path, `env` in call; `bash sh zsh env xargs eval exec source sudo su doas pkexec` never pass. Errors: `command_not_allowed`, `tool_not_allowed`, `policy_invalid`.

### Hash-approved scripts
Agent may write a script and run it by ABSOLUTE path only after the owner approves it (sha256 + path). Approval COPIES it to `<data-dir>/approved/<sha256>` (0500); the copy runs without the allowlist. Errors `script_not_approved`, `script_changed`. Owner CLI: `--list-scripts`, `--approve-script PATH` (shows content+hash, exit 3), `--approve-script PATH --sha256 H [--script-args '*']`, `--revoke-script PATH|SHA`; also Settings -> Agent scripts.

### Signed commands (Tier C)
Gateway signs every tool_call (live, parked, dequeued) with Ed25519 (`relay-signing.key` in gateway data dir) covering device_id, call_id, tool, timeout_ms, mutable, iat/exp, nonce, args hash. Clock tolerance +-120 s; nonce replay store `seen-nonces.jsonl`. Modes: `auto` (default; required once a key is pinned), `--require-signed` (recommended on servers; no pin = refuses all), `--allow-unsigned`. Failure -> `signature_invalid`, audit `refused_signature`.

### audit.log
`<data-dir>/audit.log` JSONL 0600, append-only, rotates at 10 MB x 5. Each call: `start` (write-ahead) + `end` with `decision` (read, no_confirmation_required, unattended, approved, denied, refused_read_only, refused_unattended_queue, refused_policy, pinned_script, refused_script_*, refused_catalog, refused_upgrade, refused_signature, refused_audit_unavailable). In unattended mode, if `start` cannot be written the call is refused (fail closed). Stays on the machine.
Keywords: confirmation, requires_confirmation, confirm_live_mutable, trusted_dirs, policy.json, command allowlist, approve-script, signed commands, Ed25519, signature_invalid, audit.log, rejected_by_device, read_only_device, confirmação, política de comandos, trilha de auditoria, assinatura, script aprovado

## satellite tools reference terminal filesystem jobs net_check sys_check browser

Every tool takes optional `target` (computer alias from `list_devices`). The gateway strips it before sending to the satellite.
- `terminal`: runs `$SHELL -l -c <command>` (login shell), own process group, streaming, timeout (default 600000 ms, max 3600000), cancel kills the tree (SIGTERM, 2 s, SIGKILL). cwd must be inside allowed folders (none = `nenhuma pasta liberada`). The command itself is NOT sandboxed: control is confirmation + cwd + profile/policy.
- `terminal_job` (`action` start|list|logs|stop): detached process, output `<data>/jobs/<id>.log`, index `jobs/index.json` reattaches after app restart. Max 8 jobs (`busy`), unknown id `job_not_found`. `start` idempotent by call_id; `logs` uses byte cursor `since`, `max_bytes` <= 64 KiB. Survives cancel/Stop. A `start` with no destination is NOT parked in the offline queue; with no satellite goes to server sandbox if allowed, else 403 `terminal_jobs_not_enabled`.
- `filesystem` (`action` read|write|list|stat; `path`, `content`, `append`, `create_dirs`, `offset`, `max_bytes`): paths resolve `~`, `..`, symlinks against canonical allowed roots (`caminho fora das pastas liberadas`). Nonexistent allow-dirs are dropped. Parks offline like terminal.
- `net_check` (read-only): `ping`, `tcp` (host,port), `http` (one GET, <=5 redirects, body <=2 KB; returns status, ttfb_ms, total_ms, tls_days_left...), `dns`, from THAT machine; `targets` <= 10 in parallel -> `results`, `ok`, `failed`.
- `sys_check` (read-only, no shell): `uptime`, `cpu` (~1 s sample), `memory`, `disk` (optional `path`), `top` (`by` cpu|memory, `limit` <= 20; never command line or env), `all`; each reply has `summary`. Use for CPU/RAM/disk monitoring instead of shell commands.
- `browser`: Chrome on the HOST with a dedicated profile `<data>/chrome-profile`, random debug port on 127.0.0.1, CDP. Actions `status, navigate, read, click, type, close`; http/https only. No Chrome = `Chrome não encontrado` (set `chrome_path`). Not for servers; omit from `bridge_tools` there.
- `site_credentials` (`fill`) / `site_credential_fill`: gateway issues a single-use ticket (30 s, bound to call and exact domain); satellite redeems at `POST /relay/credential/redeem` and fills the CURRENT page only if host == ticket domain. Password never reaches logs/UI/result.
- `agent_delegate` / `delegate_status`: run coding CLIs from `settings.delegate_agents`; the task is ONE argv argument (no shell interpolation); `wait:false` = detached job polled with `delegate_status`.
- `page` is NOT a satellite tool (Chrome extension); asking the satellite gives `unknown_tool`.
- `desktop_observe`/`desktop_act`: see safety (needs `can_desktop`; macOS/Windows only, Linux `unsupported_platform`).
Keywords: terminal, terminal_job, filesystem, net_check, sys_check, browser, site_credentials, agent_delegate, delegate_status, jobs, busy, job_not_found, CDP, Chrome, ferramentas do satélite, comando no computador, monitorar CPU, verificar rede, jobs em segundo plano

## multiple computers alias tags default target routing

Each pairing = one device (`dev-xxxx`, kind satellite) with: `alias` (unique per user, lowercase slug `a-z0-9-` <=32 chars, derived from the computer name at pairing, editable in Settings -> Devices), `tags` (<=12), `is_default` (at most one; the user's FIRST satellite becomes default automatically, later ones only with `make_default`). `server` is a reserved alias = the gateway sandbox.
- Edit: `PATCH /api/satellite/devices/{id}` (`alias`, `tags`, `default`); list `GET /api/satellite/devices`. alias/tags/default are never overwritten by the client's hello.
- On Linux the default device name is `$HOSTNAME` (often absent in systemd) -> set alias in the invite or later in Devices. Convention: alias by function (`srv-prod`), tags by role.
- The agent calls `list_devices` first when more than one computer exists or the user names a machine, then passes `target` in terminal, terminal_job, filesystem, browser, agent_delegate, delegate_status, site_credentials (and net_check/sys_check).
Gateway resolution (`RelayHub.resolve_target`):
1. `target` given: must belong to the user, else 404 `target_not_found` (same for another user's device). Offline -> 409 `target_offline` (or parks if `on_offline=park`).
2. `target="server"` = server sandbox (terminal/terminal_job only); without `can_server_terminal` -> 403, never falls back to a satellite.
3. No `target`: none online -> sandbox/park; exactly one online -> it; several online -> the default if online, else 409 `ambiguous_target` listing aliases. Nothing is guessed.
- Agent rule (prompt): on `ambiguous_target`/`target_offline` do not retry another machine on its own; ask the user.
- Results carry `executed_on` (kind, alias, device_id, os, cwd). When the destination differs from the conversation's previous command the worker adds `destination_changed` (cwd/env/processes do not cross machines).
- Offline queue `pending_ops.device_id` stores the resolved destination; dequeue delivers only to that device (empty = legacy, any device).
- Server-terminal fallback asks 409 `confirmation_required` (`options` server|wait|cancel).
Keywords: alias, tags, default device, target, list_devices, ambiguous_target, target_offline, target_not_found, destination_changed, executed_on, server sandbox, multiple satellites, vários computadores, dispositivo padrão, apelido, destino do comando, qual computador

## offline queue and pending ops for the satellite

When a local tool (terminal, filesystem) is called and the target satellite is offline, the gateway answers `device_offline` to the worker and PARKS the op in `pending_ops`: `{op_id, user_id, device_id, call, parked_at, origin_session_id, status}`. The agent turn continues (does not wait). Spec: `docs/pending-ops.md`; code `server/src/nexus_platform_server/relay.py`.
- Park threshold in the doc is 30 s (`device_wait_ms`) - that identifier does NOT exist in the code (unverified); the worker parks when the user chooses to wait (`on_offline: "park"` in the dispatch body) or no satellite is connected.
- TTL: `PENDING_TTL_SECS = 24*3600`. Expired -> status `expired`, `tool_result{code:"timeout"}` resumes the turn, user notified. An expired op is NEVER silently executed.
- Statuses: `queued`, `delivered`, `executed`, `rejected`, `expired`, `cancelled`.
- On reconnect: `hello` -> `hello_ack{pending_count}` -> `pending_dequeue{ops}` (the satellite waits for the `catalog`, max 5 s). Read-only ops auto-execute; MUTABLE ops require local confirmation (rule `mutable AND (queued_offline OR parked > 120 s)`; effectively always for queued mutable ops). Ops are signed at park (exp = 24 h + 5 min).
- `pending_ack{decision}`: `executing` | `rejected` (-> `rejected_by_device`) | `deferred` (back to queue).
- Autonomous/unattended satellites refuse queued ops immediately (`rejected_by_device`, "redo the request now"). Observer refuses mutable ones (`read_only_device`).
- `terminal_job start` is never parked (would run hours later without context); only `filesystem` and `terminal` park.
- Cancelling a parked op (Stop in the web) removes it from the queue. Scheduled tasks/workflows with a local part: server part runs, local part is deferred to this queue.
- Satellites can claim another device's op only by explicit human decision (`claim_by_other_device`, doc only).
Keywords: pending ops, offline queue, device_offline, park, parked, pending_dequeue, pending_ack, TTL 24h, expired, requires_confirmation, queued, rejected_by_device, fila offline, operação pendente, computador desligado, expirou

## satellite sensors hooks and workflow triggers

Requires group flag `can_workflows`. Both feed the owner's workflows without opening an inbound port.

### Sensors (`<data-dir>/sensors.json`, local only)
Commands: `nexus-satellite sensor list`, `sensor check [name]`. File reloads on change; an invalid file is refused and the previous config stays. Max 32 sensors, `interval` >= 5 s.
```json
{ "sensors": [ { "name": "cpu-hot", "kind": "sys", "metric": "cpu_pct", "interval": 15,
  "when": {"op": ">", "value": 90}, "clear": {"op": "<", "value": 70}, "for": 60, "mode": "edge", "emit_clear": true } ] }
```
Kinds/metrics: `file` (target inside an allowed folder; `exists,size,count,age_s`), `process` (name substring; `running`), `sys` (`cpu_pct,mem_pct,disk_pct`; target = mount), `net` (host + `port`, TCP 3 s; `reachable,latency_ms`). Fields: `when`/`clear` (hysteresis), `for` (debounce s), `mode` edge (default, once) | level (repeats every `cooldown` s, min 30), `emit_clear`. Not implemented: `usb`, `command`. Sensors pause when the satellite is paused/unpaired. Event = hook `sensor-<name>` (prefix reserved), payload `{sensor,kind,metric,state:fired|cleared,value,at}`. `hello.sensors` announces only name/kind/metric.

### Hooks mode A (CLI)
`nexus-satellite hook send <name> [--file F | --data JSON | stdin] [--wait SECS]`, `hook list`. Exit codes: 0 delivered, 2 usage, 3 queued not confirmed (will be delivered), 4 rejected. Spool `<data>/hooks/outbox/` (0600), `hooks/rejected/` pruned after 7 days. Name `[a-z][a-z0-9_-]{0,63}`, payload <= 256 KiB, spool <= 500. Gateway rate limit 120/min per device (then `retry`). Works in any profile incl. observer. On servers run as the service user with `NEXUS_SATELLITE_DATA_DIR=/var/lib/nexus-satellite`.

### Hooks mode B (HTTP receiver)
`nexus-satellite hook secret <name>` prints a 64-hex secret once and writes `<data>/hooks/receiver.json` (0600): `bind` (default `127.0.0.1:18970`; non-loopback REQUIRES `tls_cert`+`tls_key`), `allow_ips`, `hooks.<name>.secret` (>= 32 chars). `POST /hook/<name>` with `Content-Length`, body <= 256 KiB, headers `X-Nexus-Timestamp` (+-300 s), `X-Nexus-Nonce` (16-64 chars, single use), `X-Nexus-Signature: sha256=<HMAC-SHA256(secret, "<ts>.<nonce>.<body>")>`. `202` = spooled; any auth failure = same `401`; 60 req/min and 10 failures/min per IP then `429`; 64 connections.

### Workflow side
`triggers: [{type: hook, hook: deploy, device: <id>}]` and `[{type: satellite, sensor: cpu-hot, state: fired|cleared|any, device: <id>}]`; read with `${trigger.event.body.x}`, `${trigger.event.source}` (`satellite:<device_id>`). Payload is untrusted. `--profile edge` machines only receive hooks.
Keywords: sensors, sensors.json, hooks, hook send, hook secret, receiver.json, 18970, HMAC, X-Nexus-Signature, edge, workflow trigger, can_workflows, type satellite, sensores, gatilho, evento, disparar workflow

## releasing and updating the satellite

Release (mandatory per version, from root CLAUDE.md):
1. Bump version in `satellite/src-tauri/Cargo.toml`, `Cargo.lock`, `tauri.conf.json` (currently 0.5.0); commit; tag `satellite-vX.Y.Z`; push. CI `.github/workflows/satellite-linux.yml` (tag trigger) builds x86_64 + aarch64 pure-CLI binaries on ubuntu-22.04 and attaches `nexus-satellite-<ver>-linux-<arch>.tar.gz` (+ .sha256) to the GitHub Release.
2. Run `satellite/scripts/publish.sh X.Y.Z` (needs authenticated `gh`; options `--no-mac`, `--keep N` default 2; env `NEXUS_PLATFORM_DATA_DIR` default `~/.nexus-platform`, `NEXUS_PLATFORM_GATEWAY` default `http://localhost:18900`). It waits for the 2 Linux binaries (~15 min), builds + attaches the Mac DMG (macOS only, `make_dmg.sh`; checks tauri.conf.json == version), verifies SHA-256, copies to `<data_dir>/satellite-dist/`, prunes to the 2 newest versions, and checks `/relay/version`. Skipping it means the Linux one-liner and Mac card deliver the OLD version.
3. Confirm `curl localhost:18900/relay/version` -> `latest_app_version` = X.Y.Z (also `{min_app_version, supported_protocol_versions}`). `GET /api/satellite/download` lists files.
- `min_app_version` default `0.1.0`, override with `NEXUS_PLATFORM_SATELLITE_MIN_VERSION`. A satellite below it (or protocol with no intersection) enters "Update required": `upgrade_required`, refuses every call, retries every 120 s.
- `latest_app_version` is informational only. There is NO auto-update; the satellite never downloads binaries. (bridge-protocol.md still mentions auto-update: not implemented.)
- Update a Mac: install the new DMG over the app. Update a Linux server: re-run install.sh WITH the original `--profile/--allow-dir/--policy/--groups` (no new code needed), or swap `/usr/local/bin/nexus-satellite` manually (`systemctl stop` -> `install -m 0755` -> `start`). Verify `nexus-satellite --version`, journal `STATE connected`.
- Rollback: `install.sh --version <old>` (must still be in `satellite-dist/`, only 2 kept, and >= min_app_version), or restore a saved copy of the old binary. Pairing is unchanged.
- Publishing a Chrome extension is separate (`chrome/build.sh`).
Keywords: release, publish.sh, satellite-dist, satellite-vX.Y.Z, tag, Cargo.toml, tauri.conf.json, min_app_version, latest_app_version, upgrade_required, update required, rollback, no auto-update, /relay/version, publicar satélite, atualizar, versão mínima, reverter versão

## satellite logs and troubleshooting

### Where the logs are
- Satellite log (redacted): `<data-dir>/logs/satellite.log` (+`.1`, rotated at startup if > 5 MiB). macOS: `~/Library/Application Support/br.com.opex.nexus-platform.satellite/logs/` (tray -> "Open logs folder"). Linux service: `/var/lib/nexus-satellite/logs/` and `journalctl -u nexus-satellite -f`.
- journal/stdout lines: `PAIRED device_id=...` (first time), `POLICY rules=N file=...`, `SIGNED mode=Auto pinned=<kid|none>`, `STATE connected` (also disconnected/paired/update-required states). Audit: `<data-dir>/audit.log`.
- Quick health: `systemctl status nexus-satellite`, `nexus-satellite --version`, `pgrep -a nexus-satellite` (must be exactly one), `curl <gateway>/relay/version`.

### Symptom -> cause -> fix
| symptom | cause | fix |
|---|---|---|
| offline, last_seen stuck | service down / no network; backoff 1-30 s | `systemctl status`, journal, curl `/relay/version` from host |
| reconnects every ~30 s, `device_replaced` ("another instance took over") | two processes with same token (service + manual, cloned VM) | keep ONE instance; if cloned, revoke and re-pair |
| `código inválido ou expirado` | code used/expired (10 min), `pair_code_invalid`, or 429 `pair_rate_limited` | generate new code, wait 1 min |
| `TLS obrigatório fora de loopback` | http:// outside loopback/tailnet | use https or *.ts.net / 100.64.0.0/10 |
| pair-code 403 `satellite_not_enabled` | empty `bridge_tools` or `can_satellite:false` | fix config, restart gateway |
| 4401 / "dispositivo foi revogado" / "credencial ... revogada ou expirou" | revoked, 90-day refresh expired, or reused old refresh (clone) | new code, re-pair |
| exit 2 "token não persiste" after restart | unit lacks `--persist-token` | add it |
| `upgrade_required` / "versão X abaixo do mínimo" | below `min_app_version` | update binary |
| `protocol_mismatch` | incompatible protocol major | update the older side |
| `unknown_tool` / agent lacks tool | tool not in `bridge_tools` or worker not respawned / chat not new | edit, restart gateway, new chat |
| no `list_devices` | none of terminal/filesystem/browser/net_check/sys_check/desktop_* in bridge_tools | add one |
| `ambiguous_target` / `target_offline` / `target_not_found` | see multiple computers | pass `target` or set default |
| `read_only_device` | observer/--read-only | change profile on the machine, restart |
| terminal hangs then refused on a server | interactive profile, nobody to confirm | use autonomous+policy or observer |
| `command_not_allowed`, `policy_invalid`, `script_not_approved` | policy/hash approval | adjust policy, `--approve-script` |
| `signature_invalid` expired/future | clock off > 120 s | enable NTP |
| `signature_invalid` different key | gateway key regenerated | re-pair (pin changes only this way) |
| exit 2 "autônomo exige ao menos uma pasta liberada" (restart loop) | autonomous without `--allow-dir` | add it |
| terminal fails "This account is currently not available" | old install with nologin shell | reinstall latest install.sh or `usermod -s /bin/bash nexus-satellite` |
| `timeout` / 504 | command > `timeout_ms` or policy `limits.timeout_ms` | use `terminal_job` |
| `Chrome não encontrado` | browser tool without Chrome | install Chrome / `chrome_path`; omit on servers |
| `caminho fora das pastas liberadas` | path outside / missing allow-dir | fix `--allow-dir` (folder must exist) |
| installer `o gateway não publica binário Linux <arch>` / `hash diferente do esperado` | satellite-dist missing file / bad download | run publish.sh, retry |
Keywords: logs, satellite.log, journalctl, audit.log, STATE connected, PAIRED, device_replaced, signature_invalid, protocol_mismatch, upgrade_required, unknown_tool, troubleshooting, diagnóstico, satélite offline, não conecta, erro de pareamento, logs do satélite

## chrome extension and ios app

### Chrome extension (page tool)
Manifest V3 extension "Nexus" (`chrome/`): side panel chat + lets the agent read/act on the user's real tab via the `page` tool, always through the gateway (`<origin>/api/...`, `<origin>/ext/...`); it does not use the satellite.
- Install: `cd chrome && ./build.sh [version]` -> `chrome/dist/nexus-chrome-<ver>.zip` and `chrome/dist/unpacked/`; gateway serves the newest zip at `GET /downloads/chrome` (override dir `NEXUS_PLATFORM_CHROME_DIST`). Without the store: chrome://extensions -> developer mode -> Load unpacked -> `chrome/dist/unpacked`.
- Enable on the server: `[workers] bridge_tools` must include `page` (e.g. `"terminal,page"`); otherwise the tool does not exist in the worker. Restart gateway + new chat.
- Pair: Settings -> Devices -> "Connect Chrome extension" (password again, code `XXXX-XXXX`, 10 min, single use, 3 active); in the extension enter server (https; http only localhost/127.0.0.1) + code; Chrome asks origin permission once. Device token kind `chrome` (stored hashed; cannot call the general API or relay); sign out revokes. Rate limit 5 attempts/min/IP, 40 global.
- Toolbar badge: green dot = connected idle; gray `!` = disconnected/expired; teal `...` = working; orange `1` = awaiting your confirmation.
- Confirmation: `click`, `type`, `navigate` (and unknown actions) ask Allow/Deny in the panel ("always on this site" optional, revocable); reads run freely. `type` refuses password/OTP/card fields.
- Errors: `extension_offline` (no panel connected for 45 s; panel must be OPEN), `unsupported_action` (`js`, `fill_login`, `extract`, `save_flow`, `replay`, `flows`; `js` is unsupported because of strict CSP/no eval), `user_denied`, `timeout`. Queue per user, 16 commands, max 5 min each. Optional CORS list `NEXUS_PLATFORM_EXT_ORIGINS`.

### iOS app
Native SwiftUI (iOS 17+), code `ios/`, bundle `br.com.opex.nexus-platform`. Pair: Settings -> Devices -> "Connect iPhone" -> password -> QR (server + single-use code, 10 min); app: Scan QR (no password on the phone); `POST /mobile/pair` -> device token (kind `ios`, Keychain) renews short JWT via `/mobile/device-token`. HTTPS required, except tailnet hosts (`*.ts.net`, 100.64.0.0/10) in Release. Revoke on web -> next 401 returns to the QR screen. Features: chat per bot, HITL (`ask_user`, tool confirmations), attachments, vault (kanban, calendar, tables, dashboards, PDF, notes editor), Apps tab, pt/en/es. Push: `POST /api/devices/push`, but real APNs sending is OFF (`NullPushSender`, route replies `deliverable:false`). Share Extension not implemented. Not tested with a real gateway/device/APNs per docs.
Keywords: chrome extension, page tool, side panel, extension_offline, unsupported_action, build.sh, /downloads/chrome, iOS app, QR pairing, APNs, push, iPhone, extensão do Chrome, ferramenta page, aplicativo iOS, parear iPhone, notificações push
