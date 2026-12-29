# Event queue

Microsoft 365 and Google workflow triggers go through a durable queue on the gateway.

```
poller -> events.db -> dispatcher -> user's worker (match, run)
```

The poller only inserts, so events keep being collected while a worker cannot start. The dispatcher
takes each event to the worker, which answers with the matching workflows; every event x workflow
pair is one *delivery*.

## Producer process

`python -m nexus_platform_server.events` polls the connectors and writes into `events.db`, so events
keep being collected while the gateway is down or being updated (unit template:
`scripts/nexus-events.service`). It is optional: without it the gateway polls by itself, and it takes
over again whenever the producer stops (a file lock in `<home>/run/` decides, nothing to configure).
The producer exits on purpose once a restore is requested or the databases were replaced; the service
manager restarts it. The command line restore refuses while a poll is running: stop the producer
first. If the whole machine is off nothing is collected; on return the pollers catch up with what the
provider still has.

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

Only these are retried automatically. Any other error stays `failed`, because the step may already
have sent or saved something. Connector tools (`gmail`, `m365_*`, ...) that answer `ok: false` now
fail the workflow step. **Limit:** inside an `agent` step a connector error is only part of the
agent's text and does not fail the step; and a model error that blocks an agent step re-runs the
whole step, including anything it had done before the error.

## Operating

**Workflows > Event queue**: the owner filters by state or block, reads the error, retries one, the
selection or everything filtered, discards, or runs again from the first step (which repeats every
step). Bulk retries run at most 20 per minute per workflow. **Admin > Event queue** (master) shows
everyone's state, error code and block, never the content of the events.

API: `GET /api/event-queue` (`state`, `workflow_id`, `block_key`, `since`, `until`, `limit`,
`offset`), `POST /api/event-queue/retry` (`ids` or filters, `fresh`), `POST /api/event-queue/discard`,
`GET /admin/event-queue`.

A disabled account's deliveries are held; an offboarded or deleted account's are erased. Finished
and discarded deliveries are kept 30 days, the rest 90. State is in `<home>/events.db` (in backups).

## Not in the queue yet

Cron, webhooks, satellite hooks and vault/kanban/flow events still use the worker's own outbox
(where a rate-limited event waits instead of being dropped).
