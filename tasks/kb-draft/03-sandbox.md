## server terminal sandbox what it is and when it is used instead of the satellite

The agent's `terminal` normally runs on the user's own computer through the satellite. The server terminal sandbox is "plan B": when NO satellite is connected and the user's group plan has `can_server_terminal`, the command runs in an isolated Docker container managed by the gateway (never inside the worker process, because workers share the gateway UID and could read `platform.db` and keys).
- A connected satellite ALWAYS wins, even for skills that say `runs_on: server`.
- If the user refused the command on the satellite, the refusal is returned as is; it never falls back to the server. The fallback only covers "computer offline/absent".
- Without `can_server_terminal` and with no satellite the call returns `device_offline` and the command is parked in the pending queue (24 h).
- One long-lived container per user, created at the first command, removed after `idle_secs` of inactivity. `/workspace` persists in `<user home>/terminal-workspace`.
- Good for: scripts over data, `git clone` + tests, API calls, file conversions. NOT the user's machine: `~/project`, installed programs, VPN and `localhost` services do not exist there. A `cwd` outside `/workspace` fails with `cwd_outside_sandbox`. To "run my project" the user needs the satellite.
- Every result carries `executed_on` (`kind: device|server`; for the sandbox `{kind: "server", sandbox: true, os: "linux", network: <mode>}`). If the destination changes from the previous command, the result gains `destination_changed` (cwd, env and processes do not carry over).
- Result fields: `exit_code`, `stdout`, `stderr` (16 KB inline, the rest spills to `vault://.tool-cache/terminal-<op>-stdout.txt`), `duration_ms`, `workspace: {used_mb, quota_mb, over_quota}`.
- Source docs: `docs/server-terminal.md`; code: `server/src/nexus_platform_server/terminal_dispatch.py`, `terminal_sandbox.py`.

Keywords: sandbox, server terminal, terminal on the server, container, docker, /workspace, executed_on, can_server_terminal, satellite fallback, device_offline, caixa isolada, terminal no servidor, terminal do servidor, contêiner, sem satélite, computador offline, onde roda meu comando

## server terminal confirmation card run on server dont ask again wait for my computer

When the sandbox would be used, the gateway answers 409 `confirmation_required` and the worker shows a destination card in the chat naming the SERVER sandbox. Options:
- Run on the server: worker resends with `confirmed=true`; the gateway executes in the sandbox.
- Run on the server and don't ask again in this conversation: applies only to that conversation and only while the worker is alive; never becomes a user default.
- Wait for my computer to come back: shown only if the user has a paired, non-revoked computer; resends with `on_offline=park` and the command goes to the pending queue (24 h).
- Cancel: nothing runs.
- `confirmed` is set by worker code in the dispatch body; the model cannot forge it through `args`.
- Skills with `runs_on: any` (or `server`) in frontmatter skip the card when no satellite is connected and the plan has `can_server_terminal`. The worker sends `skill_runs_on` in the dispatch body and the result carries `executed_on.auto_confirmed = "skill_runs_on"`. Default without `runs_on`: `device` if the skill has `requires: satellite` or uses a machine tool, otherwise `any`. The active skill is the last one opened with `skill_view`.
- `runs_on` covers skills only, not scheduled tasks: a scheduled task with no such active skill still goes through the card.
- Streaming: when the core has a progress sink the worker sends `stream: true`; the gateway replies `application/x-ndjson` with `tool_progress` chunks (`seq`, `stream`, `chunk_b64`, up to 256 KiB each) then a final `tool_result`. The web UI does not render partial chunks yet (docs).
- A command in flight when the satellite drops becomes `unknown`; the gateway does not re-execute it.

Keywords: confirmation card, confirmation_required, run on the server, dont ask again, wait for my computer, cancel, runs_on, skill_runs_on, auto_confirmed, on_offline park, cartão de confirmação, executar no servidor, não perguntar novamente, esperar meu computador, caixa isolada, terminal no servidor

## server terminal setup rootless docker nexus-terminal image platform.toml

Install checklist for the gateway host (production Linux):
1. Docker Engine for the gateway user, recommended ROOTLESS on a dedicated daemon (access to the regular daemon equals root on the host). Prereqs on Debian/Ubuntu: `uidmap`, `dbus-user-session`; `sudo loginctl enable-linger nexus`; `curl -fsSL https://get.docker.com/rootless | sh`; `systemctl --user enable --now docker`.
2. cgroup v2 with `cpu cpuset io memory pids` delegated: `/etc/systemd/system/user@.service.d/delegate.conf` with `[Service]` `Delegate=cpu cpuset io memory pids`, then `systemctl daemon-reload` and re-login. Check: `docker info --format '{{.SecurityOptions}} {{.CgroupVersion}}'` (expects rootless and 2).
3. Gateway service env: `DOCKER_HOST=unix:///run/user/<nexus-uid>/docker.sock`.
4. Build the image on the same daemon: `docker build -t nexus-terminal:latest server/terminal-image` (shell, git, curl, jq, python; no compilers, no sudo, no docker). Edit `server/terminal-image/Dockerfile` to add tools and rebuild.
5. `platform.toml`:
```
[workers]
bridge_tools = "terminal"      # terminal must be in the bridge list
[terminal]
enabled    = true              # default false
image      = "nexus-terminal:latest"
docker_bin = "docker"          # or full path
idle_secs  = 900               # default 900
```
6. Restart the gateway. On boot it removes orphan containers (`label=nexus.terminal=1`). macOS dev: Docker Desktop is enough (UID 1000).
- Verify: `curl -H "Authorization: Bearer $MASTER_JWT" "$GATEWAY/admin/terminal/status"` returns `{"enabled": true, "available": true, "image": "nexus-terminal:latest"}`.
- Isolation test: `cd server && uv run pytest tests/test_terminal_sandbox_integration.py -q` (skipped without Docker/image).

Keywords: rootless docker, nexus-terminal:latest, docker build, platform.toml, [terminal] enabled, docker_bin, idle_secs, DOCKER_HOST, cgroup v2, delegate, bridge_tools, /admin/terminal/status, instalar docker, imagem docker, configurar terminal no servidor, caixa isolada, container

## server terminal enable per group plan flags limits quota and network modes

Enable in UI: Admin -> Groups -> (group) -> Terminal ("Enable terminal on the server"). Or API (PATCH replaces the WHOLE `flags` object, so include existing fields such as `models`):
`curl -X PATCH "$GATEWAY/admin/groups/$GROUP_ID" -H "Authorization: Bearer $MASTER_JWT" -H 'content-type: application/json' -d '{"flags": {"can_server_terminal": true, "terminal_cpu": 1, "terminal_mem_mb": 512, "terminal_timeout_s": 120, "terminal_network": false}}'`
Flags (live in `flags_json`; clamps from `terminal_sandbox.py`):
- `can_server_terminal` false (default OFF; no change for groups without it)
- `terminal_cpu` 1.0; `terminal_mem_mb` 512 (64..16384); `terminal_timeout_s` 120 (1..3600)
- `terminal_max_concurrent` 2 (1..8); over the limit: 429 `busy`
- `terminal_disk_mb` 1024 (0 = no quota; max 1048576)
- `terminal_max_jobs` 0 (0 = jobs off, max 4); `terminal_job_timeout_s` 3600 (60..86400)
- `terminal_network` false; `terminal_egress_allow` [] (domain list)
Network modes (shown in `executed_on.network`): (a) none = `--network none` (default); (b) filtered = `terminal_egress_allow` set, container on Docker `--internal` network `nexus-term-internal` and only reaches listed domains via proxy container `nexus-term-egress`; (c) full = `terminal_network: true` with empty list. The list wins over full network.
- List syntax: `pypi.org` (exact), `*.pythonhosted.org` (subdomains, not the apex), `host:8443`, `host:*`; no port = 80 and 443 only.
- Anti-SSRF: non-public IPs (loopback, RFC1918, link-local/metadata 169.254.169.254, CGNAT, local IPv6) are ALWAYS refused, so the company's internal network is unreachable.
- List changes apply on the next command; MODE changes apply when the container is recreated (`docker rm -f nexus-term-<user_id>` or idle).
- Proxy decisions: `docker logs nexus-term-egress` (JSON line per connection, allow/deny).

Keywords: can_server_terminal, terminal_cpu, terminal_mem_mb, terminal_timeout_s, terminal_network, terminal_egress_allow, terminal_max_concurrent, terminal_max_jobs, terminal_job_timeout_s, group flags, egress proxy, allowlist de domínios, limites do plano, habilitar para grupo, rede do sandbox, sem rede

## server terminal workspace quota terminal_disk_mb and clear workspace

`/workspace` inside the sandbox is the host directory `<user home>/terminal-workspace` and persists across container recreation.
- Quota flag `terminal_disk_mb` (default 1024, `0` = unlimited; Admin -> Groups -> Terminal).
- Before EACH command the gateway measures `/workspace` (bounded scan). Over quota: HTTP 413 `workspace_quota_exceeded` with `used_mb` / `quota_mb` and an instruction to delete files or use "Clear workspace"; the command does NOT run.
- The quota is checked between commands, not during: one command can exceed it (`workspace.over_quota` in the result); later commands are refused until space is freed. No quota for job logs.
- User UI: Settings -> Terminal shows usage and clears it. API: `GET /api/terminal/workspace`, `POST /api/terminal/workspace/clear`. Clear stops the user's container and jobs and deletes only the contents of `terminal-workspace` (never the vault).
- Permission errors on workspace files: on Linux the container runs with the gateway's UID, so the `terminal-workspace` directory must belong to it.
- Back up/retain `terminal-workspace` if the content matters (user data).
- To get a file out of /workspace into the vault, use `workspace_transfer` (see the vault section).

Keywords: workspace_quota_exceeded, terminal_disk_mb, /workspace, terminal-workspace, clear workspace, disk quota, 413, limpar workspace, cota de disco, espaço em disco, área de trabalho do servidor, Settings Terminal, caixa isolada

## server terminal container hardening audit jobs and troubleshooting

Hardening (fixed in `terminal_sandbox.run_args`, not per plan): non-root user (gateway UID on Linux); `--cap-drop ALL` + `no-new-privileges`; `--read-only` rootfs with `/tmp` tmpfs 256 MB; only bind mount is `/workspace`; `--pids-limit 256`; `--memory` = `--memory-swap` (no swap); `--network none` by default; no provider keys, no agent env, no Docker socket; `timeout -k 2 <s>` inside the container capped by the plan.
Audit: every command is a row in `terminal_audit`: `GET /admin/terminal/audit?limit=100&user_id=<id>` (master JWT).
Operate: `docker ps --filter label=nexus.terminal=1` (label `nexus.user=<id>`); `docker rm -f nexus-term-<user_id>`; after rebuilding the image remove containers or restart the gateway.
Long jobs (`terminal_job` tool; opt-in with `terminal_max_jobs` > 0 AND sandbox on; worker must be restarted to get the tool): `action=start` (`command`, `cwd?`, same confirmation card, returns `job_id`), `list`, `logs` (`job_id`, `since?`; returns `next_since`, up to 64 KB per call), `stop` (kills the tree). Job state is in gateway memory: a gateway restart or turning the sandbox off ENDS all jobs ("jobs lost on gateway restart"). A live job postpones idle removal. Users never see each other's jobs.
Errors:
- 503 `server_terminal_unavailable`: `[terminal] enabled = false`, Docker down, `DOCKER_HOST` missing, or image not built.
- 429 `busy`: reached `terminal_max_concurrent`.
- `cwd_outside_sandbox`: `cwd` not under `/workspace`.
- 413 `workspace_quota_exceeded`.
- Strange limits in rootless mode: check cgroup delegation.

Keywords: container hardening, cap-drop, read-only, pids-limit, terminal_audit, /admin/terminal/audit, terminal_job, server_terminal_unavailable, busy, cwd_outside_sandbox, jobs lost on restart, docker rm -f, segurança do container, auditoria, tarefas longas, erro terminal servidor, caixa isolada, terminal no servidor indisponível

## sandbox cannot see the vault workspace_transfer tool to_vault to_workspace binary files

The terminal sandbox (`/workspace`) and the vault are different directories; the sandbox cannot see the vault. `vault_*` tools and `http_call save_to` ALWAYS act on the server's vault, never on the sandbox. `vault_write` is UTF-8 text only, so a binary built in the sandbox (pptx, xlsx, pdf, zip, images) cannot leave via vault_write. Use the `workspace_transfer` tool (`core/src/platform_core/tools/workspace_transfer_tool.py`); never improvise bridges with `http_call` or headers, and never poll for a file no tool will create.
Args: `direction` = `"to_vault"` | `"to_workspace"` (the tool uses `to_workspace`, not `to_sandbox`), `workspace_path` (`/workspace/deck.pptx` or `deck.pptx`; other absolute paths and `..` escapes are rejected), `vault_path` (vault-relative, e.g. `decks/deck.pptx`).
Recipe to deliver a binary:
1. Run `terminal` and check `executed_on.sandbox: true`.
2. Build the file under `/workspace` (e.g. `python make_deck.py` writes `/workspace/deck.pptx`).
3. Call `workspace_transfer {direction:"to_vault", workspace_path:"/workspace/deck.pptx", vault_path:"decks/deck.pptx"}`.
4. Cite the file using exactly the returned `link` (`vault://decks/deck.pptx`) as the markdown href.
Reverse (stage a vault file for the sandbox): `direction:"to_workspace"`, then read it in `terminal`.
- Server-side copy via `.part` temp file then rename; max 200 MB (`MAX_TRANSFER_BYTES`); source must be a file.
- Error "no sandbox workspace for this user": run a terminal command first so the workspace exists, or the terminal is on a satellite.
- With a satellite connected the file is already on the user's disk and the tool does not apply.

Keywords: workspace_transfer, to_vault, to_workspace, vault_write text-only, binary file, pptx, xlsx, pdf, zip, save_to, sandbox cannot see vault, copiar arquivo do sandbox para o vault, arquivo binário, caixa isolada, /workspace, link vault://

## server socket tool dns tcp icmp ping smtp dialog from the gateway

The `socket` tool opens TCP/UDP connections FROM THE SERVER (in the gateway, never the worker) for e.g. MX lookups, port checks, SMTP recipient verification. Source: `docs/server-socket.md`, `server/src/nexus_platform_server/socket_dispatch.py`, `socket_policy.py`.
Group flags (Admin -> Groups -> Socket): `can_server_socket` false (off); `socket_allow` [] (empty = deny all; entries `host:port`, `host:*`, `*.domain:port`, `1.2.3.4:port`); `socket_timeout_s` 15 (1..120); `socket_max_bytes` 65536 (max 1 MiB); `socket_max_concurrent` 4 (1..16). Tool visibility is decided at worker spawn (`NEXUS_PLATFORM_SOCKET=1`: respawn the worker to make it appear); authorization is re-checked by the gateway on every call. No per-call confirmation (admin approved the destination); audit in `socket_audit` (`GET /admin/socket/audit`).
Errors: 403 `socket_not_enabled`, 403 `destination_not_allowed`, 403 `destination_blocked` (resolved IP not public; loopback/RFC1918/link-local/metadata only pass if the literal IP is in the allowlist), 429 `busy`, 403 `smtp_data_blocked`, 501 `icmp_unavailable`. The host is resolved in the gateway and the connection goes to the validated IP (no DNS rebinding).
Modes:
- DNS: `dns: {name, type}` (MX default; A, AAAA, TXT, NS, CNAME, PTR, SOA, SRV), queries `host:port` (default `8.8.8.8:53`, must be in the allowlist), TCP retry on truncation; returns `result.dns` with `rcode` and records.
- TCP ping: `connect_only: true`; `duration_ms` is the latency.
- ICMP ping: `ping: {count, timeout_s}` with IPv4 `host`, max 10; any allowlist entry matching the host is valid. Unprivileged ICMP socket.
- Dialog: `dialog: {steps: [...]}` up to 20 steps on one connection; step keys `send`/`send_base64`, `until`, `until_regex`, `idle_ms`, `timeout_s`, `starttls: true`. SMTP example regex `^\d{3} ` skips `250-` lines. `DATA`/`BDAT` on ports 25/465/587/2525 are refused (it verifies recipients, does not send mail). Many providers block outbound 25.
- Raw: `host`, `port`, `protocol` tcp|udp, `send`/`send_base64`, `until`, `read_bytes`, `tls` (direct TLS). Return: `connected`, `resolved_ip`, `bytes_sent/received`, `data`, `data_base64`, `truncated`, `timed_out`, `duration_ms`.
Fix for `icmp_unavailable` (the sysctl example value is generic Linux practice, not from the repo docs, unverified): on Linux put the gateway's GID in `net.ipv4.ping_group_range`, e.g. `sysctl -w net.ipv4.ping_group_range="0 2147483647"` (or the specific GID range).

Keywords: socket tool, can_server_socket, socket_allow, socket_audit, icmp_unavailable, ping_group_range, destination_not_allowed, destination_blocked, smtp_data_blocked, MX lookup, DNS query, TCP ping, SMTP dialog, consulta DNS, verificar porta, ping no servidor, tomada de rede, soquete

## analysis sandbox analyze action csv datatable restricted python

The `analyze` action of the CSV and datatable tools (`vault_csv`, `datatable_tool`) runs a user script in `core/src/platform_core/tools/_sandbox.py` (`run_sandbox`). It is separate from the terminal sandbox: it runs in the worker host as a Python subprocess, not in Docker.
- Preloaded: `duckdb`, `pandas` as `pd`, `numpy` as `np`; `t` = DataFrame built from the rows/CSV; helpers `assert_row_count`, `assert_no_nulls`, `assert_unique`, `assert_range`, `assert_full_coverage`.
- Restricted builtins (after imports): `exec`, `eval`, `compile`, `__import__`, `open`, `input` are removed, so no arbitrary imports or file access. Doc says no filesystem writes and no network. Note: this is builtin-stripping inside a subprocess, not an OS-level jail (unverified beyond the code reading).
- Timeout: 30 s (`_SANDBOX_TIMEOUT`); on expiry error `Script timed out after 30s`, `exit_code: -1`, `ok: false`.
- Output: `print()` stdout capped at 4000 chars (`_OUTPUT_CAP`), then `... (truncated, N total chars)`; stderr also capped at 4000.
- Result JSON: `output`, optional `error`, `ok`, and `exit_code` when non-zero.
- Network is unavailable by design: scripts mentioning `http(s)://`, `httpfs` or `read_csv_auto('http...` that fail get `hint` (NETWORK_HINT): download the file to the vault with `http_call` + `save_to` (`insecure_tls: true` only for bad certificates; the user is asked to confirm), then run `vault_csv` on the vault path.
- Context passed to the subprocess goes through a temp JSON file that is deleted afterwards.

Keywords: analyze, vault_csv, datatable, restricted python, pandas, duckdb, numpy, sandbox de análise, 30 seconds timeout, output cap 4000, NETWORK_HINT, http_call save_to, análise de csv, script python restrito, caixa isolada sem rede

## dashboard sql sandbox duckdb limits and what is denied

Publishable dashboard query widgets run SQL through `core/src/platform_core/dashboards/sql_sandbox.py` (`run_query`), because dashboards can be public and their SQL is written by users or agents. Isolation is enforced by DuckDB itself, not just a denylist.
Constants: `MAX_ROWS = 500`, `TIMEOUT_S = 10.0`, `MEMORY_LIMIT = "256MB"`, `THREADS = 2`.
Per query:
1. New in-memory DuckDB connection (`:memory:`), closed afterwards.
2. Only the files declared in `source.tables` are loaded, materialized as real in-memory tables (CSV views copied, not lazy).
3. Then `SET temp_directory=''` (no disk spill; over-budget fails with OutOfMemory), autoload/autoinstall known extensions off, `SET enable_external_access=false`, `SET lock_configuration=true`.
4. Only then the statement runs, wrapped as `SELECT * FROM (...) LIMIT 501`, under a wall-clock timer that calls `con.interrupt()`.
Denied / errors (verbatim):
- `only SELECT / WITH queries are allowed`; `only a single SELECT / WITH statement is allowed` (exactly one statement of type SELECT); `sql is required`.
- File access (read_csv, read_text, glob, COPY TO, ATTACH, INSTALL, LOAD, http/httpfs) fails because external access is disabled and config locked.
- Timeout error: `consulta excedeu o tempo limite (10s)`. Result has `truncated: true` when more than 500 rows.
- Validation denylist in `dashboards/widgets.py` (`_FORBIDDEN_SQL`): `read_*(`, `*_scan(`, `glob(`, `getenv(`, `current_setting(`, `pragma_*(`, `duckdb_*(`, `query(`, `query_table(`, `load_extension(`, `install_extension(`, `sniff_csv(`, `FROM '...'`/`JOIN '...'` string sources, and `;`. This is defence in depth.
- Tested against duckdb 2.0.1; rerun `tests/test_dashboards_sql_sandbox.py` after upgrading DuckDB.
- Table SQL names come from the file path (`Dados/vendas.csv` becomes `dadosvendas`).

Keywords: dashboard sql sandbox, duckdb, sql_sandbox, run_query, enable_external_access, lock_configuration, MAX_ROWS 500, timeout 10s, memory_limit 256MB, source.tables, consulta excedeu o tempo limite, SQL do dashboard, painel publicado, caixa isolada, widget query

## where does my command run decision table satellite server sandbox worker never

Quick table (which path executes what):
| Situation | Where it runs |
|---|---|
| Satellite connected (any plan) | the user's computer; the satellite confirms locally; `executed_on.kind: device` + `alias` |
| No satellite, plan has `can_server_terminal` | server sandbox container, `/workspace`, `executed_on.sandbox: true`, after the confirmation card (no card with skill `runs_on: any|server`) |
| No satellite, no `can_server_terminal` | does not run: `device_offline`, parked in pending queue 24 h |
| Satellite connected but user refused | refused; never falls back to the sandbox |
| Worker process | NEVER runs `terminal` (invariant: workers share the gateway UID) |
| `socket` (DNS/TCP/ICMP/SMTP) | gateway, per group allowlist, no sandbox container |
| `analyze` (vault_csv/datatable) | restricted Python subprocess, no network, 30 s |
| dashboard widget SQL | DuckDB per query, locked, 10 s / 256MB / 500 rows |
Rules:
- Always read `executed_on` on every terminal result; never assume a path. Machine tools (`terminal`, `terminal_job`, `filesystem`, `browser`, `agent_delegate`) take an optional `target` (device alias); with several computers pass `target` every time and call `list_devices` when unsure. `ambiguous_target` / `target_offline`: ask the user, do not retry another machine.
- A computer with `read_only` refuses everything except queries (file reads, `net_check`, `sys_check`, job logs): do not retry a refused write (`read_only_device`). A computer with `unattended` runs changes without asking its owner.
- For resource checks use `sys_check`; for reachability from a machine use `net_check`.
- `vault_*` and `http_call save_to` always act on the server vault; use `workspace_transfer` between sandbox and vault.
- Sub-agents have NO `terminal` and no `ask_user`; do not delegate approvals or unpacking.
- Per-tool availability is gated by plan flags (`can_server_terminal`, `terminal_max_jobs`, `can_server_socket`, `can_workflows`, `can_dashboards`) and by the bridge tool list `[workers] bridge_tools`.

Keywords: where does my command run, executed_on, satellite, server sandbox, read_only_device, read_only, unattended, target, list_devices, device_offline, tool gating, onde roda meu comando, caixa isolada, terminal no servidor, computador do usuário, dispositivo somente leitura, worker nunca executa
