# Satellite hooks (mode A: CLI push)

A paired satellite can feed events to the owner's workflows without opening any
inbound port. It only uses the outbound relay WebSocket it already has.

```
nexus-satellite hook send <name> [--file F | --data JSON | stdin] [--wait SECS]
nexus-satellite hook list
```

Exit codes: `0` delivered, `2` usage/validation, `3` queued but not confirmed
(still on disk, will be delivered), `4` rejected.

## Flow

1. The CLI writes `<data>/hooks/outbox/<id>.json` (dir 0700, file 0600, atomic
   rename). `<id>` is 32 lowercase hex and doubles as the idempotency key.
2. The running app/daemon pumps the spool on its 1 s tick (max 20/tick, resend
   after 20 s) as `hook_event {hook, hook_id, payload_b64, created_at}`.
3. The gateway validates, checks the group's `can_workflows`, rate-limits per
   device (120/min) and forwards to the owner's worker
   (`POST /workflows/events/hook`). It answers `hook_ack {hook_id, status, code?}`:
   `accepted` (deleted from spool), `rejected` (moved to `hooks/rejected/` with
   a `.reason`, pruned after 7 days) or `retry` (kept; resent later).
4. The worker queues `hook.received` in the durable outbox, deduplicated by
   `satellite:<device_id>:<hook_id>`, so at-least-once resend never double-runs.

## Trust

* `source` is `satellite:<device_id>` taken from the authenticated relay
  connection, never from the frame.
* Payload is untrusted data: workflows read it only as `${trigger.event.body.x}`
  in stage `args`.
* Limits: name `[a-z][a-z0-9_-]{0,63}`, payload ≤ 256 KiB, spool ≤ 500 items.
* Workflow side: `triggers: [{type: hook, hook: deploy, device: <optional id>}]`.

Not yet: restricted edge profile and the satellite HTTP receiver (mode B).
