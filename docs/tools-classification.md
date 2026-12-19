# Tool classification by resource locality

**Principle:** classification comes from the **resource the tool touches**, not from a runtime permission. A tool that touches the user's machine **does not exist in the server's worker** — neither disabled nor hidden: **absent** (invariant #1: security by physical absence).

**MUST / MUST NOT / MAY** follow RFC 2119.

## Decision rule (every new tool goes through here)

> Does the tool open a process, read/write the local filesystem, talk to a browser installed on the machine, or use ports/resources of the user's machine?
>
> **YES ⇒ LOCAL** (satellite/host only, via the bridge). **NO ⇒ SERVER** (worker).

When in doubt: LOCAL. Reducing the worker's power is always the safe direction.

## Initial table

### LOCAL — run only on the satellite (or the extension, for page tools)

| tool | local resource | notes |
|---|---|---|
| `terminal` | the machine's processes (satellite) **or the server's sandbox** (plan `can_server_terminal`, no satellite — bridge §13) | end-to-end streaming/cancel (bridge §6); on the server: no partial streaming yet |
| `filesystem` (read/write/list/stat) | the user's files | paths resolved on the satellite; stub in the worker only with `filesystem` in `bridge_tools` and a plan with a satellite |
| `terminal_job` | long-running processes (satellite, or the server's sandbox without a satellite) | destination decided by the gateway (satellite wins) |
| `browser` (CDP / managed Chrome) | dedicated browser per context | dedicated profiles stay on the satellite |
| `page` | the user's real Chrome tab | in phase 4, delivered via a remote-aware extension |
| `site_credential_fill` | site login in the local browser | secret only via a single-use ticket (bridge §8) |
| `agent_delegate` / `delegate_status` | coding CLIs (claude/codex/opencode) | watchdog/cancel via the bridge |
| `acp_call` | local subprocess (ACP bridge) | same |
| `desktop_observe` / `desktop_act` | the computer's screen, mouse and keyboard | macOS/Windows only; mutable; require `can_desktop` + `can_satellite` and a vision model (`docs/satellite-desktop.md`) |

### SERVER — run in the worker

| tool | resource |
|---|---|
| `vault_tool`, `history_recall` | the user's vault on the server |
| `kanban_tool` | boards (markdown in the vault) |
| `memory_tool`, `state_tool` | agent state |
| `skill_manage` | the user's skills (goes through `guard.py`) |
| `http_call` | outbound network from the server |
| `web_search`, `scrape/fetch`, `email` | the server's network/SMTP (phase 2) |
| `ask_user` | HITL via the gateway (web/iOS/panel/satellite) |
| `notify_user` / push | gateway |
| `session_dispatch`, `nexus_sessions`, `bot_config`, `teams` | control plane |
| `calendar` / scheduler, heartbeat drivers | server (always-on) |
| `nexus_kb_search` and future KB tools | global KB (phase 5) |

Delivery nuance: `page`/browser touch a **local** resource (LOCAL class), but the delivery channel can be the satellite **or** the Chrome extension — what doesn't change is the prohibition on their existing in the worker.

## Worker registry assembly

```
registry_worker = nexus registry
                 − LOCAL tools            (physical absence, not a flag)
                 + proxy stubs of the LOCAL tools enabled for the user
                   (dispatch = bridge; catalog comes from the gateway)
                 + new SERVER tools       (phase 2+)
```

nexus rules that still hold in the worker: `MCP_SERVER_FORBIDDEN_TOOLS` is never advertised; HITL follows the answer-chokepoint (invariant #3); a user skill only calls what is in the turn's registry (invariant #4).

## Changing a classification

Reclassifying a tool (SERVER⇄LOCAL) requires: an update to this doc + a `catalog_version` bump + a registry test proving the correct absence/presence (the phase 1 smoke test already covers the initial case).
