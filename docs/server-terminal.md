# Terminal on the server (sandbox) — installation and operation

The agent's `terminal` normally runs on the user's machine, through the
**satellite**. This document describes the alternative path: for the groups the
administrator enables, when **no satellite is connected**, the command runs in an
**isolated sandbox on the server**.

> Invariant (master plan §10.1, amended): the terminal **never runs inside the
> worker process**. It runs on the satellite or in a container managed by the
> gateway. Workers share the gateway's UID; a terminal there would read the
> database (`platform.db`) and the control plane's keys.

## 1. How it works

```
worker ──POST /internal/bridge/dispatch (tool=terminal)──▶ gateway
                                                           │
            user's satellite connected? ──yes──▶ relay → satellite (confirms locally)
                                                           │ no
            plan with can_server_terminal? ──no──▶ device_offline (pending queue, 24 h)
                                                           │ yes
            gateway replies 409 confirmation_required ──▶ worker shows the destination card in the chat
              ├─ "Run on the server" ──▶ worker resends confirmed=true ──▶ gateway executes in the sandbox
              ├─ "Wait for my computer" ──▶ resends on_offline=park ──▶ pending queue (24 h)
              └─ "Cancel" ──▶ nothing runs
```

- **A connected satellite always wins.** The sandbox is only plan B.
- **Per-command confirmation, in the chat**, with the destination made explicit ("it will run on the
  SERVER, in a sandbox"). The card offers: *Run on the server*, *Run on the
  server and don't ask again in this conversation*, *Wait for my computer to
  come back* (only shown if the user has a paired, non-revoked computer) and
  *Cancel*. The `confirmed` field is set by the worker code in the dispatch body;
  the model cannot forge it through `args`.
- **"Don't ask again" applies only to the conversation** and only while the worker
  is alive; it never becomes a user default, and the destination choice of one conversation
  never affects the others.
- **Machine-independent skills (`runs_on`).** If the conversation's active skill
  (the last one opened with `skill_view`) declares `runs_on: any` (or `server`) in the
  frontmatter, `terminal` with no satellite connected runs in the sandbox **without a card**,
  as long as the plan has `can_server_terminal`. The worker sends `skill_runs_on`
  in the dispatch BODY (never in `args`); the result carries
  `executed_on.auto_confirmed = "skill_runs_on"`. Default without `runs_on`: `device`
  if the skill requires `requires: satellite` or uses a machine tool; otherwise `any`.
  A connected satellite still always wins (even for `server`) and a refusal
  on it is never bypassed.
- **A refusal never falls back to the server.** The fallback only applies to "computer
  offline/absent". If the user refused the command on the connected satellite, the
  result comes back as is.
- **The destination is part of the operation.** Every result carries `executed_on`
  (`device` or `server`). When the destination changes relative to the conversation's
  previous command, the result gains `destination_changed` (from, to and a note
  saying that the previous directory, variables and processes do not exist
  there), so the model does not assume the other machine's state.
- **One container per user**, long-lived, created on the first command and
  removed after inactivity (`idle_secs`). The user's `/workspace` **persists**
  in `<user home>/terminal-workspace`.
- **Audit:** each command becomes a row in `terminal_audit`
  (`GET /admin/terminal/audit`).
- **Result:** `exit_code`, `stdout`, `stderr` (16 KB inline; beyond that the full
  text goes to `vault://.tool-cache/terminal-<op>-stdout.txt`),
  `duration_ms` and `executed_on` (`kind: server`, `sandbox: true`, `network`).

### Disk quota and `/workspace` cleanup

- Plan flag `terminal_disk_mb` (default 1024; `0` = no quota; Admin → Groups →
  Terminal). Decision: it lives in `flags_json` like the other `terminal_*` flags, with no new column.
- **Before each command** the gateway measures `/workspace` (bounded scan). Above
  the quota: HTTP 413 `workspace_quota_exceeded` (with `used_mb`/`quota_mb` and the
  instruction for the model to delete files or for the user to use "Clear workspace"); the
  command does not run. Every result carries `workspace: {used_mb, quota_mb, over_quota}`.
- The user sees usage and clears it via **Settings → Terminal** (`GET /api/terminal/workspace`,
  `POST /api/terminal/workspace/clear`): it stops the user's container/jobs and deletes only
  the contents of their own `terminal-workspace` (never the vault).

### Partial output streaming

The worker sends `stream: true` in the dispatch body (only when the core has a progress
sink). The gateway replies `application/x-ndjson`: lines
`{"type":"tool_progress","seq","stream":"stdout|stderr","chunk_b64"}` (chunks ≤ 256 KiB,
monotonic `seq`, bridge-protocol §6.4) and, at the end, `{"type":"tool_result","status","body"}`.
Pre-execution responses (409 confirmation, 413 quota, 400) remain plain JSON. The worker
republishes the chunks as a `tool_progress` session event and returns the
final result to the loop unchanged (full output/spill works as before).

### What the sandbox is (and is not)

It is good for: scripts over vault data, `git clone` + tests, API calls,
file conversions, tasks that do not depend on the user's machine.

It is not the user's machine: `~/project`, installed programs, VPN, services on
`localhost` and their operating system **do not exist** on the server. A `cwd`
outside `/workspace` fails with `cwd_outside_sandbox`. To "run my
project", the user needs the satellite.

## 2. Container security posture

Fixed in code (`terminal_sandbox.run_args`), not configurable per plan:

| Control | Value |
|---|---|
| User | non-root (gateway UID on Linux) |
| Capabilities | `--cap-drop ALL`, `no-new-privileges` |
| Filesystem | `--read-only`; `/tmp` on `tmpfs` (256 MB); only bind mount: `/workspace` |
| Processes / memory | `--pids-limit 256`; `--memory` = `--memory-swap` (no swap) |
| Network | `--network none` by default; the plan can enable a **domain list** (proxy-filtered network, section 2.1) or full network |
| Secrets | only the user's entitled credentials that the command names (`$NAME` or the bare name), resolved by the gateway and masked in the output (best effort). No provider keys, no agent `env`, no Docker socket |
| Time | `timeout -k 2 <s>` inside the container; plan ceiling |

Per-plan limits (group `flags` fields): `can_server_terminal` (default
**false**), `terminal_cpu` (1.0), `terminal_mem_mb` (512), `terminal_timeout_s`
(120), `terminal_network` (false), `terminal_max_concurrent` (2),
`terminal_egress_allow` (domain list, empty), `terminal_max_jobs` (0 =
jobs off), `terminal_job_timeout_s` (3600).

### 2.1 Network: three modes

| Mode | When | What the sandbox reaches |
|---|---|---|
| **No network** (default) | `terminal_egress_allow` empty and `terminal_network` false | nothing (`--network none`) |
| **Filtered** (recommended when network is needed) | `terminal_egress_allow` with domains | only the domains in the list, via proxy |
| **Full** | `terminal_network: true` and empty list | the entire internet (and whatever host network Docker routes) |

The list **wins** over full network: with both, the filtered mode applies (the most restrictive).

How filtered network works:

```
sandbox ──(internal network "nexus-term-internal", no route out)──▶ proxy "nexus-term-egress" ──▶ internet
```

- The sandbox container sits on a Docker `--internal` network: it has no DNS and no
  route out. `curl --noproxy '*'`, access by IP and access to the gateway fail.
- The only path is the **proxy** (a "sidecar" container with the same image,
  attached to the internal network and to the bridge). The sandbox receives `HTTP(S)_PROXY` with a
  **per-container token**; the proxy requires that token, only opens connections to what
  is in the group's list and logs every decision (`docker logs nexus-term-egress`,
  one JSON line per connection: `allow`/`deny`, user, host, port, reason).
- **List:** `pypi.org` (exact), `*.pythonhosted.org` (subdomains, **not** the
  domain itself), `host:8443`, `host:*`. No port = only 80 and 443.
- **Anti-SSRF:** the proxy resolves the host and connects to the already-validated IP. Any non-public
  IP (loopback, RFC1918, link-local/metadata `169.254.169.254`, CGNAT,
  local IPv6) is **always** refused, even if the admin lists it — the proxy is on the
  same machine as the gateway. Consequence: **you cannot enable services on the company's
  internal network** this way.
- Changing the list takes effect on the user's next command (the proxy reloads
  `<data>/egress/rules.json`, which only the gateway writes, mode 0600). Changing the
  **mode** (no network ↔ filtered ↔ full) takes effect when the container is recreated
  (inactivity or `docker rm -f nexus-term-<id>`).
- The sandbox does not mount `<data>/egress`: it cannot see other users' rules or tokens.
- Requirements: the image must have `python` (the repository's has it); the gateway's
  data directory must be shareable with Docker (on Docker Desktop,
  `/Users` already is).
- Local test: `GET /admin/terminal/status` and, with a group user, ask for
  `curl https://pypi.org` (passes) and `curl https://example.net` (403 from the proxy).

## 3. What must exist on the server

Checklist (production Linux):

1. **Docker Engine** accessible to the gateway user — **recommended: rootless
   mode**, on a daemon dedicated to this use. Giving the gateway access to the regular
   Docker daemon is equivalent to giving it root on the host.
2. **cgroup v2** with the `cpu`, `memory` and `pids` controllers delegated to the
   daemon's user (required for `--cpus`, `--memory` and `--pids-limit` to
   take effect in rootless mode).
3. **The `nexus-terminal:latest` image** built locally (section 4).
4. **Disk** for each user's `terminal-workspace` (there is no automatic quota
   yet — plan a per-volume quota or monitoring).
5. **Backup/retention** of `terminal-workspace` if the content matters: it is
   user data.
6. Network per plan: prefer the **domain list** (section 2.1); the first time, it creates
   the `nexus-term-internal` network and the `nexus-term-egress` container.
   The host must let default-bridge containers reach the internet.

macOS (development): Docker Desktop is enough; the container uses UID 1000.

## 4. Step-by-step installation

> The Docker installation commands below follow the flow documented by the
> Docker project, but **vary by distribution and version** — check the official
> documentation ("Run the Docker daemon as a non-root user (Rootless
> mode)") before applying in production.

### 4.1 Rootless Docker for the gateway user

As the Unix user that runs the gateway (here, `nexus`):

```bash
# prerequisites (Debian/Ubuntu): uidmap, dbus-user-session
sudo apt-get install -y uidmap dbus-user-session

# let the user's service keep running after logout
sudo loginctl enable-linger nexus

# install and start the rootless daemon
curl -fsSL https://get.docker.com/rootless | sh
systemctl --user enable --now docker
```

Delegate the cgroup controllers to the user (root):

```bash
sudo mkdir -p /etc/systemd/system/user@.service.d
sudo tee /etc/systemd/system/user@.service.d/delegate.conf >/dev/null <<'EOF'
[Service]
Delegate=cpu cpuset io memory pids
EOF
sudo systemctl daemon-reload
```

Restart the user's session (or the server) and confirm:

```bash
docker info --format '{{.SecurityOptions}} {{.CgroupVersion}}'   # expects "rootless" and 2
docker run --rm --cpus 1 --memory 128m --pids-limit 64 hello-world
```

The gateway needs to see the daemon's socket. In the service unit:

```ini
Environment=DOCKER_HOST=unix:///run/user/<nexus-uid>/docker.sock
```

### 4.2 Build the sandbox image

At the repository root, on the same host/daemon as the gateway:

```bash
docker build -t nexus-terminal:latest server/terminal-image
```

The image contains a shell, `git`, `curl`, `jq` and Python — no compilers, no
`sudo`, no Docker. To add tools, edit
`server/terminal-image/Dockerfile` and rebuild (containers in use are
recreated when they become idle or the gateway restarts).

### 4.3 Wire it into the gateway (`platform.toml`)

```toml
[workers]
bridge_tools = "terminal"        # the `terminal` tool must be in the bridge list

[terminal]
enabled   = true
image     = "nexus-terminal:latest"
docker_bin = "docker"            # or the full path
idle_secs = 900                  # removes the container after 15 min unused
```

Restart the gateway. On boot it removes orphan containers (`label=nexus.terminal=1`)
from a previous run and, on each sweep cycle, the idle ones.

### 4.4 Enable for a group

In the UI: **Admin → Groups → (group) → Terminal**. Check "Enable
terminal on the server", adjust CPU, memory, time and network, and save. The section
shows whether the sandbox is ready (Docker and image found).

Via the API (replaces the entire `flags` object — include the existing fields,
for example `models`):

```bash
curl -X PATCH "$GATEWAY/admin/groups/$GROUP_ID" \
  -H "Authorization: Bearer $MASTER_JWT" -H 'content-type: application/json' \
  -d '{"flags": {"can_server_terminal": true, "terminal_cpu": 1, "terminal_mem_mb": 512,
                 "terminal_timeout_s": 120, "terminal_network": false}}'
```

The default is **off**: without the flag, nothing changes for the group.

### 4.5 Verify

```bash
# sandbox state (master)
curl -H "Authorization: Bearer $MASTER_JWT" "$GATEWAY/admin/terminal/status"
# {"enabled": true, "available": true, "image": "nexus-terminal:latest"}
```

With a group user and no satellite connected, ask the agent: "run `ls` and
`curl example.com`". Expected: a confirmation card naming the server, `ls` executing
in `/workspace`, `curl` failing for lack of network (no domain list
and with `terminal_network` off) and a row in
`GET /admin/terminal/audit`.

Automated isolation test (needs Docker and the image; skipped without
them): `cd server && uv run pytest tests/test_terminal_sandbox_integration.py -q`.

## 5. Operation

- **List containers:** `docker ps --filter label=nexus.terminal=1`
  (label `nexus.user=<id>` indicates the owner).
- **Take down a user's container:** `docker rm -f nexus-term-<user_id>`; the next command recreates it.
- **Update the image:** rebuild and remove the containers (`docker rm -f` or restart the gateway).
- **Audit:** `GET /admin/terminal/audit?limit=100&user_id=<id>` (master).
- **Troubleshooting:**
  - `server_terminal_unavailable` (503): `enabled = false`, Docker down,
    `DOCKER_HOST` missing from the gateway's environment or image not built.
  - Command refused with strange limits in rootless mode: check the
    cgroup delegation (4.1).
  - `busy` (429): the user reached `terminal_max_concurrent`.
  - Workspace files without write permission: the container runs with the gateway's
    UID on Linux; the `terminal-workspace` directory must belong to it.

## 6. Long-running jobs (`terminal_job`)

For services (dev server, watcher, long build) that must outlive the
turn. **Opt-in per group:** `terminal_max_jobs` > 0 (default 0) and the sandbox
on; the worker only gets the tool after restarting.

- `action=start` (`command`, `cwd?`) — asks for the same confirmation as `terminal`,
  naming the destination and that the service will keep running in the background; returns `job_id`.
- `action=list` — the user's jobs (`running` / `finished` / `stopped`, `exit_code`).
- `action=logs` (`job_id`, `since?`) — output from the `since` cursor; the
  response carries `next_since`, so **reattaching in another turn or conversation** is just
  calling again with the last cursor. Up to 64 KB per call.
- `action=stop` (`job_id`) — kills the whole tree (`/proc` sweep by
  `NEXUS_OP=job-<id>`).
- The command goes through an environment variable (`NEXUS_JOB_CMD`), never interpolated into the
  wrapper's shell; the group's `timeout` (`terminal_job_timeout_s`) ends the job
  by itself. The log is read **inside** the container — the gateway never reads workspace
  files from the host (the sandbox could swap them for a symlink).
- A live job postpones removal of the container for inactivity. **Restarting the gateway
  or turning off the sandbox ends the jobs** (the state belongs to the gateway, in memory).
- Isolation: a user never sees or stops another's job.

## 7. Limitations

- **`runs_on` only covers skills, not scheduled tasks.** A scheduled task with no active
  skill `runs_on: any|server` still goes through the destination card.
- **Command already in flight when the satellite drops:** the result becomes `unknown` and the
  gateway does not re-execute by itself (mutating is not idempotent). Idempotency by
  `op_id` and the **satellite's** reattachable jobs are specified in
  `bridge-protocol.md` §14 and depend on the satellite implementing them.
- **The `/workspace` quota is checked between commands, not during:** a single
  command may exceed the quota (the result carries `workspace.over_quota`); the
  following ones are refused until space is freed. There is no quota for the jobs' log.
- **Partial streaming only reaches the chat as a `tool_progress` event on the
  session bus** (the core publishes; the web does not render it yet — the UI shows the final
  result). With `docker` injected (tests) the chunks come out at the end of the command.
- **Filtered network does not reach the company's internal network** (anti-SSRF, by design).
- **Job state is in memory only:** it does not survive a gateway restart.
