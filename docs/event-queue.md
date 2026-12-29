# Event queue

Event-driven workflow triggers go through a durable queue on the gateway.

```
pollers, cron, webhooks, satellite hooks -> events.db -> dispatcher -> user's worker (match, run)
running workers (vault, kanban, flow)    -> their outbox -> collected by the dispatcher
```

Producers only insert, so events keep being collected while a worker cannot start. The dispatcher
takes each event to the worker, which answers with the matching workflows; every event x workflow
pair is one *delivery*.

## Sources

| Source | Produced | With the worker stopped |
|---|---|---|
| Microsoft 365, Google | gateway pollers | collected |
| `cron` | gateway clock, from the schedules each worker declared | fires (wakes the worker) |
| `webhook` | `POST /webhook/<token>` on the gateway | received |
| `hook`, `satellite` | satellite relay | accepted |
| `vault`, `kanban`, `flow` | the worker's own outbox, collected every 3 s while it runs | they only happen inside it, except external vault edits: files modified meanwhile raise events at its next start (deletions do not) |

A worker declares schedules and webhook token hashes while it runs, so a workflow is known to the
producers a few seconds after being enabled.

**Missed cron times** (nothing was producing) are not run by themselves: they appear as one `failed`
entry with code `missed` and their count; retry runs it once. An `every N ...` schedule runs once on
return.

**Webhooks** need no session: the secret in the address is the credential (the gateway keeps only its
hash). Body up to 256 KiB, queued as data (`${trigger.body.x}`), 60 per minute per address, answer
`202 {"ok": true}`. An `Idempotency-Key`, `X-GitHub-Delivery` or `X-Request-ID` header makes a resend
harmless. Unknown address or inactive account: 404. Kanban lane webhooks are not part of this and
stay reachable only through the worker.

## Producer process

`python -m nexus_platform_server.events` runs the pollers and the cron clock, so events keep being
collected while the gateway is down or being updated (unit template: `scripts/nexus-events.service`).
It is optional: without it the gateway does this itself, and takes over again whenever the producer
stops (file locks in `<home>/run/` decide, nothing to configure).

To keep receiving webhooks during a gateway outage too, give it `NEXUS_EVENTS_HTTP=127.0.0.1:<port>`
and have the reverse proxy send `/webhook/` there, with the gateway as fallback. Satellite hooks need
the gateway; the satellite keeps them and resends.

The producer exits on purpose once a restore is requested or the databases were replaced; the service
manager restarts it. The command line restore refuses while a poll is running: stop the producer
first. If the whole machine is off nothing is collected; on return the pollers catch up with what the
provider still has, and webhook senders must resend.

## Delivery states

| State | Meaning |
|---|---|
| `pending` | waiting to be sent |
| `running` | the run is executing |
| `waiting` | the run stopped at an approval gate |
| `ok` | finished |
| `failed` | the run failed, or the worker restarted in the middle of it (`interrupted`); not retried by itself |
| `blocked` | something outside the workflow has to change; released by a signal or a probe |
| `discarded` | dropped by its owner |

## Blocks

| `block_key` | Cause | Released by |
|---|---|---|
| `auth:m365`, `auth:google` | account not connected, expired, or permission not granted | reconnecting; probe |
| `policy:m365`, `policy:google`, `policy:can_workflows` | feature or write access turned off | any admin change; probe |
| `conn:<server>` | MCP server not connected | any admin change; probe |
| `workflow:<id>` | disabled, invalid or deleted after matching | a workflow change; probe |
| `llm:provider` | model quota, auth or overload | probe |
| `rate:<workflow>` | more than 20 runs in the last minute | 10 s |
| `worker:<user>` | the worker did not start or answer | 5 s, doubling up to 5 min |

**Probe:** one delivery of each block is tried at a time (1 min, doubling up to 1 h). If it goes
through, the rest of that user's group follows. A released delivery resumes its run: finished steps
do not repeat.

A step that did not finish is `failed` too: `truncated` (an agent step ran out of its tool-result
budget or iterations), `agent_reported_failure` (its reply starts with the stage's `fail_prefix`) and
`interrupted`. None of these is repeated by itself, whatever `retry.max_attempts` says.

Only these are retried automatically. Any other error stays `failed`, because the step may already
have sent or saved something. Connector tools (`gmail`, `m365_*`, ...) that answer `ok: false` now
fail the workflow step. **Limit:** inside an `agent` step a connector error is only part of the
agent's text and does not fail the step; and a model error that blocks an agent step re-runs the
whole step, including anything it had done before the error.

## Operating

**Workflows > Event queue**: the owner filters by state or block, reads the error, retries one, the
selection or everything filtered, discards, or runs again from the first step (which repeats every
step). Retries (one or many) run one at a time per
workflow, oldest first: each waits until no run of that workflow is executing, and at most 20 start
per minute. New events are not held back by them. Discarding a `pending` retry cancels it. **Admin > Event queue** (master) shows
everyone's state, error code and block, never the content of the events.

API: `GET /api/event-queue` (`state`, `workflow_id`, `block_key`, `since`, `until`, `limit`,
`offset`), `POST /api/event-queue/retry` (`ids` or filters, `fresh`), `POST /api/event-queue/discard`,
`GET /admin/event-queue`.

**The agent** has the `event_queue` tool (`list`, `retry`, `discard`; filters `state`,
`workflow_id`, `error_code` or `ids`), over `/internal/event-queue` with the worker's instance token,
so it only sees its own user's queue. In a chat, more than one entry asks first. Unattended (workflow,
scheduled or card run) there is no card, and the gateway retries only `failed`/`blocked` entries, never
from the start, at most 2 times per entry, and never the calling workflow's own.

A disabled account's deliveries are held; an offboarded or deleted account's are erased. Finished
and discarded deliveries are kept 30 days, the rest 90. State is in `<home>/events.db` (in backups).
