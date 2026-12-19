<p align="center">
  <img src="docs/assets/banner.svg" alt="Nexus Platform — enterprise AI agents, self-hosted, source available" width="100%">
</p>

<p align="center">
  <img alt="Source Available" src="https://img.shields.io/badge/license-Source%20Available-0f5c57?style=for-the-badge">
  <img alt="Free for Personal Use" src="https://img.shields.io/badge/Free%20for-Personal%20Use-2e7d32?style=for-the-badge">
  <img alt="Free for Education and Research" src="https://img.shields.io/badge/Free%20for-Education%20%26%20Research-2e7d32?style=for-the-badge">
  <img alt="Commercial License Available" src="https://img.shields.io/badge/Commercial%20License-Available-b45309?style=for-the-badge">
</p>

<p align="center">
  <a href="#what-is-nexus-platform">Overview</a> ·
  <a href="#architecture-at-a-glance">Architecture</a> ·
  <a href="#licensing">Licensing</a> ·
  <a href="COMMERCIAL.md">Commercial use</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="SECURITY.md">Security</a>
</p>

> **Source available, not open source.** Free for personal, educational, research and evaluation use. Production business use requires a commercial license — see [Licensing](#licensing). *The license documents are drafts pending legal review.*

## What is Nexus Platform?

A multi-user, self-hosted server for AI agents: **one server instance, N users**, each with their own vault, skills, sessions and credentials, sharing infrastructure (models, keys, quota). Built for a single organization, with isolation by permission and namespace.

| | |
|---|---|
| 🗄️ **Vault** | Per-user knowledge and content store: notes, kanban, calendar, skills, workflows and dashboards live in the vault as editable files. |
| 🧠 **Agent runtime** | `platform_core` — the agent loop, tools, memory and skills, run in an isolated worker process per user. |
| 🔀 **Workflows & dashboards** | YAML-defined workflows with triggers and publishable dashboards, enabled per group. |
| 🔑 **Gateway & control plane** | Auth, plans and quota, worker supervision, and an LLM proxy that injects provider keys and meters usage — keys never reach users. |
| 🖥️ **Satellite** | A small Tauri app that hosts local tools (terminal, files, browser) and connects **outbound only** — no inbound port on workstations. |
| 📱 **Clients** | Web chat, admin backoffice, iOS app and Chrome extension. |

## Architecture at a glance

```mermaid
flowchart LR
    subgraph Clients
        W[Web chat]
        A[Admin backoffice]
        I[iOS app]
        C[Chrome extension]
    end
    subgraph Server["Your server"]
        G["Gateway / control plane<br/>auth · plans &amp; quota · relay hub"]
        P["LLM proxy<br/>key injection · metering"]
        subgraph Workers["One worker per user"]
            U1["Worker A<br/>vault · skills · sessions"]
            U2["Worker B<br/>vault · skills · sessions"]
        end
    end
    S["Satellite (Tauri)<br/>terminal · files · browser"]
    L[(LLM providers)]

    W & A & I & C -->|HTTPS / WSS| G
    G --> U1 & U2
    U1 & U2 --> P --> L
    S -.->|outbound WSS only| G
```

| Directory | Role |
|---|---|
| [`server/`](server) | Gateway / control plane (FastAPI) |
| [`worker/`](worker), [`core/`](core) | Per-user worker and the agent engine (`platform_core`) |
| [`web/`](web), [`admin/`](admin) | Chat UI and admin backoffice |
| [`satellite/`](satellite) | Local tool host (Tauri 2) |
| [`ios/`](ios), [`chrome/`](chrome) | iOS app and browser extension |
| [`docs/`](docs) | Normative contracts — read before changing code |

---

## Developer documentation

Multi-user enterprise product built on the `nexus` engine: **one server instance, N users**, each with their own vault, skills, sessions and credentials — sharing infrastructure (models/keys, server tools, global skills). The agentic loop runs on the **server** (one worker per user); tools that touch the user's machine **exist only in the local satellite** (security by physical absence).

Enterprise scenario (not multi-tenant): isolation by permission/namespace, no per-user encryption. Full plan: `~/.opencode/plan/nexus-multiuser-platform-plan.md`.

## Layout

```
nexus-platform/
  server/    gateway/control plane (FastAPI, uv): auth, plans/quota, worker
             supervisor, relay hub (wss), LLM proxy with key injection + metering
  worker/    thin wrapper: imports the nexus loop with HOME=<user's home>
  web/       chat site (app.company.com)
  admin/     backoffice (admin.company.com): accounts, plans, org skills, usage, revocation
  satellite/ Tauri 2 app — stateless local tool host (terminal, files, CDP, delegate)
  docs/      normative contracts (read BEFORE coding any phase)
```

`nexus` comes in as a dependency via a sibling checkout (loom→nexus pattern). **No branch, no fork** of nexus: seams land in the nexus repo as features that also benefit the local product (invariant #7).

## Development setup

```
/Volumes/Projetos/
  loom/             (nexus dependency — optional; default comes from GitHub)
  nexus/            (required — sibling source of the platform)
  nexus-platform/   ← this repo
```

```bash
uv sync                       # root: single workspace (server + worker in one .venv)
uv sync --extra tts            # optional: also install Piper text-to-speech (piper-tts is GPL-3.0; not installed by default)
uv run uvicorn nexus_platform_server.app:create_app --factory --port 18900
uv run python -m nexus_platform_worker
cd web && npm install && npm run dev   # UI at http://localhost:1900 (proxy to gateway :18900)
```

Start/stop everything (gateway **and** workers) with one command — `scripts/nexus.sh`:

```bash
scripts/nexus.sh start      # gateway in the background (log in ~/.nexus-platform/logs/gateway.log)
scripts/nexus.sh stop       # stops the gateway and ALL workers, leaving no orphans
scripts/nexus.sh restart    # stop + start
scripts/nexus.sh status     # gateway, workers and health
scripts/nexus.sh logs       # follow the log
# options: --port N (default 18900) · --home DIR (default ~/.nexus-platform) · --wait SECONDS
```

`stop` only terminates processes whose command line contains `nexus_platform_server` / `nexus_platform_worker`; if the port belongs to another program, it refuses. It does not touch the terminal's Docker containers on the server (`docker ps --filter label=nexus.terminal=1`).

The **nexus code belongs to the platform** (`core/src/nexus` — pivot §5.6 of the plan): `core/` is a workspace member shipping `nexus` (transitional legacy engine) + `platform_core` (new, conformant core). **The external `nexus` repo is a read-only blueprint** — nothing in the platform depends on it. To develop against a local loom, switch the `loom-framework` source in the members to `{ path = "../../loom" }`.

## Status

| Phase | Scope | Status |
|---|---|---|
| 0 | HITL park/resume fix (nexus repo) | ✅ `ccb51c2` (branch `fix/hitl-respond-chokepoint`) |
| 1 | Skeleton + auth/plans/supervisor/LLM proxy | 🚧 this skeleton |
| 2 | Tools bridge + Tauri satellite | contract in [`docs/bridge-protocol.md`](docs/bridge-protocol.md) (before code) |
| 3 | Skills + credentials | contract in [`docs/skills-lifecycle.md`](docs/skills-lifecycle.md) |
| 4 | Remote extension + push + infra hosts | — |
| 5 | Global KB + Entra ID + SharePoint | — |

## Documentation

- **Contracts** (normative, for anyone changing the code): `docs/`.
- [`docs/architecture.md`](docs/architecture.md) ends with the *Implementation state × contract* table: where the code still deviates from the design.

## Normative contracts (`docs/`)

1. [`docs/bridge-protocol.md`](docs/bridge-protocol.md) — worker↔satellite protocol; **`protocol_version` in every message**
2. [`docs/tools-classification.md`](docs/tools-classification.md) — server-side vs satellite-only, by resource locality
3. [`docs/pending-ops.md`](docs/pending-ops.md) — satellite pending items (park/dequeue/mutable confirmation/per-device routing)
4. [`docs/skills-lifecycle.md`](docs/skills-lifecycle.md) — private → org → permissioned
5. [`docs/architecture.md`](docs/architecture.md) — gateway/workers/UDS/quota + **the 12 invariants** (do not regress)

## Licensing

Nexus is source-available. It is not open source software.

It is free for personal, educational, research, and evaluation use under the Nexus Community License.

Commercial deployment requires a separate Nexus Commercial License.

This includes production business use, paid consulting implementations, managed services, SaaS, OEM/embedding, and commercial redistribution.

See [LICENSE](LICENSE), [COMMERCIAL.md](COMMERCIAL.md), [NOTICE](NOTICE) and [THIRD_PARTY.md](THIRD_PARTY.md) for details. Contributions: [CONTRIBUTING.md](CONTRIBUTING.md) and [CLA.md](CLA.md). Security: [SECURITY.md](SECURITY.md).

**Legal review pending.** The license documents are drafts and have not been reviewed by counsel (see [docs/legal/IP-RELEASE-CHECKLIST.md](docs/legal/IP-RELEASE-CHECKLIST.md)).

Copyright © 2026 Idemir Dias Coelho. All rights reserved.
