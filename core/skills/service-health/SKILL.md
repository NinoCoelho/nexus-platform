---
name: service-health
description: Check the health of servers and services through the user's satellites with read-only sensors (CPU, memory, disk, uptime, HTTP status and latency, TLS expiry, ping, TCP port, DNS) and report OK/WARN/CRIT; use for "is the server ok", "check web-prod", "health check", "is the site up", "when does the certificate expire", or from a scheduled routine. Skip for changing anything on a server (restart, deploy, edit config), log analysis, or machines without a satellite.
type: procedure
role: operations
platform: nexus
platform_version: "0.1"
nexus_status: stable
nexus_authored_by: builtin
runs_on: device
requires: [satellite]
tools: [sys_check, net_check]
---

# service-health

Use when the user wants to know whether their servers and services are healthy. Skip when they want something *changed* on a machine: this skill only observes.

## Contract

- **Receives**: which machines (satellite aliases or tags) and which services (URLs, `host:port`) to check. If the user names none, use the list in the vault note `ops/services.md` when it exists; otherwise check every online satellite and ask which services to probe.
- **Returns**: one table per machine and one for the services, each row `OK`, `WARN` or `CRIT` with the measured value, then a one-line verdict and, only for WARN/CRIT, the likely cause and what a human should look at.
- **Read-only by design**: use only `sys_check` and `net_check`. They read OS counters and make single probes; they run even on satellites set to read-only. Never run `terminal` from this skill, even if the satellite allows it, and never try to fix what you find: propose the fix and let the owner decide.

## Procedure

1. Call `list_devices` to see the satellites (alias, tags, online). A machine that is offline is a finding (`CRIT: offline`), not an error to retry.
2. For each machine to check, call `sys_check` with `action: "all"` and `target: <alias>`. Read `cpu.usage_percent`, `memory.used_percent`, each disk's `used_percent`, `uptime.uptime_secs` and `uptime.load_avg`. If CPU is high, call `sys_check` `action: "top"` (`by: "cpu"`, `limit: 5`) on that machine to name the culprits (process names only).
3. Probe services from the machine that would see them. Call `net_check` with `targets` (up to 10 per call) and the matching `target: <alias>`: `http` for URLs (status, `total_ms`, `tls_days_left`), `tcp` for ports (`connect_ms`), `ping` for hosts (`loss_percent`, `avg_ms`), `dns` for names. One call with many targets beats many calls.
4. Classify with these defaults, unless the user or `ops/services.md` gives other limits:

   | Check | WARN | CRIT |
   |---|---|---|
   | CPU | > 80 % | > 95 % |
   | Memory | > 85 % | > 95 % |
   | Disk (any mount) | > 80 % | > 92 % |
   | Uptime | rebooted in the last 24 h | n/a |
   | HTTP | status 3xx at the final URL, or `total_ms` > 1500 | status ≥ 400, or unreachable |
   | TLS certificate | `tls_days_left` < 21 | `tls_days_left` < 7 |
   | TCP port | `connect_ms` > 500 | `reachable: false` |
   | Ping | `loss_percent` > 0 or `avg_ms` > 150 | `loss_percent` ≥ 50 or unreachable |

5. Report. Keep numbers exact as measured; round only for display. Lead with the worst finding. If everything is OK, say so in one line with the slowest and the fullest value so the user can see the margin.

## Scheduled runs

When this skill runs from a routine (heartbeat or calendar), stay silent when every row is OK and write to the user only when something is WARN or CRIT, naming the machine, the check and the value. Do not repeat an alert that was already sent about the same finding in the same state.

## Constraints

- Targets are the user's own satellites; never pick a machine the user did not name when several are online and no default exists: ask.
- `sys_check` `top` returns process names and numbers only; do not try to learn command lines.
- A satellite may be set to read-only or run a command policy: a refusal (`read_only_device`, `tool_not_allowed`) is the owner's decision. Report it and stop; do not look for another way around it.
- Say what you could not check (machine offline, probe timed out) instead of guessing.
