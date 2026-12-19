# Satellite pending-item contract (`pending_local_op`)

Reuses nexus's phase 0 HITL-park machinery: park at 30s, durable snapshot, resume as a detached turn, **answer-chokepoint** (invariant #3 — no client implements a park state machine). The difference: it is the **satellite** that resumes, and the queue lives in the gateway's **presence stub**, surviving worker eviction (invariant #6).

**MUST / MUST NOT / MAY** follow RFC 2119.

## Lifecycle

1. The worker dispatches a local `tool_call`; device offline (or not responding within `device_wait_ms`) ⇒ the gateway returns `device_offline` to the worker and **parks** the op: row `{op_id, user_id, device_id, call, parked_at, origin_session_id, status: "queued"}`.
2. The worker's turn continues (the tool parked as HITL — the LLM waits for nothing).
3. The satellite connects ⇒ `hello` ⇒ `hello_ack { pending_count }` ⇒ `pending_dequeue { ops }`:
   - **Read-only** (`mutable: false`): auto-executes.
   - **Mutable** (`mutable: true`): local confirmation required if `queued_offline OR parked_seconds > 120` (bridge §7 — an objective rule, no exception and no client/server gray zone).
4. Execution follows the normal `tool_call` lifecycle (bridge §6); the result enters the originating turn via resume.
5. `pending_ack { decision }` records the decision (executing / rejected / deferred). "Deferred" goes back to the queue.

## Per-device routing

- The op carries the **originating** `device_id` (desktop, laptop…). Dequeue **only on the right device** (implemented: `pending_ops.device_id` = resolved target; empty = no target/legacy, delivered to any device — see `satellite.md` §10).
- Explicit exception: the user **MAY** choose to execute on another of their devices in the satellite UI (`claim_by_other_device`) — always with a human decision and audited.

## Expiry

- Default TTL **24h**. Expired ⇒ status `expired`, `tool_result { code: "timeout" }` delivered to the turn (clean resume) and a notification to the user (push / HITL card).
- **NEVER** silently execute an expired op.

## Scheduled tasks with a local part

A trigger fires with the satellite offline ⇒ runs the server part and **defers** the local part to the queue (same mutability rules). The schedule doesn't fail because the laptop is closed.

## Record fields (normative)

| field | contents |
|---|---|
| `op_id` | uuid — idempotency |
| `user_id` / `device_id` | routing + revocation |
| `call` | full `tool_call` frame (with `protocol_version`) |
| `parked_at` / `status` | `queued` / `delivered` / `executed` / `rejected` / `expired` / `cancelled` |
| `origin_session_id` | session of the turn to resume |
| `requires_confirmation` | derived from the bridge §7 rule **at dequeue time** |

Long commands (10+ min) follow bridge §6: partial streaming, operation heartbeat and end-to-end cancel (Stop on the web kills the process on the satellite).
