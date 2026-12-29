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
   device (120/min) and stores the hook in the event
   queue (`docs/event-queue.md`), whether or not the owner's worker is running. It answers `hook_ack {hook_id, status, code?}`:
   `accepted` (deleted from spool), `rejected` (moved to `hooks/rejected/` with
   a `.reason`, pruned after 7 days) or `retry` (kept; resent later).
4. The queue deduplicates by `satellite:<device_id>:<hook_id>`, so at-least-once
   resend never double-runs; the dispatcher then hands it to the worker.

## Trust

* `source` is `satellite:<device_id>` taken from the authenticated relay
  connection, never from the frame.
* Payload is untrusted data: workflows read it only as `${trigger.event.body.x}`
  in stage `args`.
* Limits: name `[a-z][a-z0-9_-]{0,63}`, payload ≤ 256 KiB, spool ≤ 500 items.
* Workflow side: `triggers: [{type: hook, hook: deploy, device: <optional id>}]`.

# Mode B: HTTP receiver on the satellite

For senders that cannot run the CLI. The satellite listens itself; events go into
the same spool as mode A and travel over the relay. The receiver talks to nothing
else and runs no LLM.

Setup: `nexus-satellite hook secret <name>` prints a 64-hex secret once (rotating
it invalidates the old one) and writes `<data>/hooks/receiver.json` (0600):

```json
{ "bind": "0.0.0.0:8443", "tls_cert": "/etc/nexus/cert.pem", "tls_key": "/etc/nexus/key.pem",
  "allow_ips": ["203.0.113.0/24"], "hooks": { "deploy": { "secret": "<hex>" } } }
```

* Default bind is `127.0.0.1:18970`. Any bind outside loopback **requires** TLS
  (cert and key); otherwise the receiver refuses to start.
* No `hooks` with a secret, or a secret shorter than 32 chars: it does not start.
* `allow_ips`: exact IPs or CIDRs; empty = any origin (the signature is still required).

Request: `POST /hook/<name>`, `Content-Length` required (no chunked), body ≤ 256 KiB.

```
X-Nexus-Timestamp: <unix seconds, ±300 s>
X-Nexus-Nonce:     <16-64 chars [A-Za-z0-9_-], single use>
X-Nexus-Signature: sha256=<hex HMAC-SHA256(key = the secret string, msg = "<ts>.<nonce>.<body>")>
```

`202` = in the spool (delivery to the gateway then follows mode A). Unknown hook,
bad signature, stale timestamp and replayed nonce all return the same `401`.
Limits: 60 requests/min and 10 failures/min per IP (then `429`), 64 simultaneous
connections, 10 s read timeouts. Refusals and accepts go to the audit log.

# Edge profile

`--profile edge` (or `edge: true` in settings) is for a satellite exposed to the
internet. It advertises **zero** tool capabilities in `hello` and refuses every
remote tool call (`edge_device`), reads included, so the machine is a hook
receiver and not a remote shell. It takes precedence over the other profiles.
