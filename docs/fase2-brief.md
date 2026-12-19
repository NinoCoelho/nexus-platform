# Execution brief — Phase 2 (repo `nexus-platform`)

Self-contained for the implementing agent. Contracts that govern here: [`bridge-protocol.md`](bridge-protocol.md) (**`protocol_version` in every message**), [`tools-classification.md`](tools-classification.md), [`pending-ops.md`](pending-ops.md). Plan: `~/.opencode/plan/nexus-multiuser-platform-plan.md` §6.

**MUST / MUST NOT / MAY** follow RFC 2119.

## Goal

The worker's agent gets "hands on the user's machine": local tools (`terminal`, `browser`, `page`, `site_credential_fill`, `agent_delegate`/`delegate_status`, `acp_call`) now exist in the worker as **proxy stubs** that dispatch over the bridge to the connected satellite — security remains physical absence on the server (execution is ALWAYS on the satellite).

## Slices

### 2a — Bridge server core (this slice)

- **Device tokens**: `POST /admin/devices` (master) `{name, kind}` ⇒ `{device_id, token}` — token shown **only once** (hash in the DB); `GET`/`DELETE /admin/devices/{id}` already exist (1-click revocation, invariant #10). The satellite connects with this token.
- **Relay hub** in the gateway: WS `GET /relay/ws?token=<device token>` (the `Authorization` header is also accepted).
  - Handshake: the satellite sends `hello {device_id, app_version, os, capabilities}` ⇒ the gateway replies `hello_ack {supported_protocol_versions: [1], pending_count: 0, server_time}` + `catalog {catalog_version, tools}` (phase 2a: catalog = the deployment's `bridge_tools`, with `mutable` from a static table in `relay.py`).
  - In-memory registry `{device_id: ws}` + `{call_id: Future}`; **never persistent** (the pending queue is 2b — no connection ⇒ `device_offline`).
  - `ping/pong` (20s/10s×3), unknown frames ignored with a warning + `protocol_version` checked on EVERY frame (major ≠ 1 ⇒ `protocol_mismatch`).
- **Internal dispatch**: `POST /internal/bridge/dispatch` (auth = the worker's ephemeral instance token) `{tool, args, timeout_ms}` ⇒ the hub picks a **connected device of the user themself** ⇒ `tool_call` ⇒ waits for `tool_result` ⇒ `{ok, result|error}`. No device ⇒ `409 {"error":{"code":"device_offline"}}`. Timeout ⇒ `timeout`. Errors in the protocol's format (§11 of the bridge).
- **Worker**: the registry patch is no longer "remove only" — for the tools in `NEXUS_PLATFORM_BRIDGE_TOOLS` (env; **default empty = off** until the satellite exists), it captures the **original spec** (same schema/service for the LLM), unregisters the local tool and registers a **proxy handler** that POSTs to the dispatch (Bearer instance token, `NEXUS_PLATFORM_GATEWAY_URL`). Tools outside the list remain **absent** (invariant #1 intact).
- **Tests**: hub (handshake, versioning, unknown type), full dispatch flow with a **fake satellite** (`websockets` client in Python — present in the venv via `uvicorn[standard]`), admin mint/revoke, internal routes (401 without instance token), worker stub registration.

### 2b — Pending items + credentials (next)

`pending_local_op` (park in the presence stub's queue, `pending_dequeue` on connect, mutable confirmation — bridge §7 + `pending-ops.md`), end-to-end cancel, single-use credential ticket (bridge §8), catalog by plan permissions, output spill.

### 2c — Real Tauri 2 satellite

Pairing by code, tray (status/connection/pending items), real execution of local tools, auto-update against `min_app_version`, download on the site. **Do NOT start without a green 2b.**

## Out of scope for this slice

Tauri satellite, park/dequeue, credential tickets, infra hosts, real process cancellation on the satellite (the frame exists and is routed; killing the process is the satellite's job).

## Acceptance criteria (2a)

1. Device mint via admin; authenticated ws connection; revoked token ⇒ connection refused.
2. The fake satellite receives `tool_call` and replies `tool_result` ⇒ `POST /internal/bridge/dispatch` returns the result.
3. No satellite ⇒ `device_offline`; timeout ⇒ `timeout`; wrong frame major ⇒ `protocol_mismatch`.
4. Worker with `bridge_tools="terminal"`: the diagnostic registry includes `terminal` (proxy) and the dispatch is called (verified with an HTTP stub); without the env ⇒ `terminal` absent.
5. Whole suite green + ruff clean.
