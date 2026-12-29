# Event queue

Microsoft 365 and Google workflow triggers go through a durable queue on the gateway.

```
poller -> events.db -> dispatcher -> user's worker (match, run)
```

The poller only inserts, so events keep being collected while a worker cannot start. The dispatcher
takes each event to the worker, which answers with the matching workflows; every event x workflow
pair is one *delivery*.

## Delivery states

| State | Meaning |
|---|---|
| `pending` | waiting to be sent |
| `running` | the run is executing |
| `waiting` | the run stopped at an approval gate |
| `ok` | finished |
| `failed` | the run failed, or the worker restarted in the middle of it (`interrupted`); not retried by itself |
| `blocked` | cannot run yet; tried again, see `block_key` |

| `block_key` | Cause | Next try |
|---|---|---|
| `rate:<workflow>` | more than 20 runs in the last minute | 10 s |
| `worker:<user>` | the worker did not start or answer | 5 s, doubling up to 5 min |
| `workflow:<id>` | disabled, invalid or deleted after matching | 1 min, doubling up to 1 h |
| `policy:can_workflows` | the group no longer allows workflows | 5 min |

A disabled account's deliveries are held; an offboarded or deleted account's are erased.
Finished deliveries are kept 30 days, the rest 90.

## Operating

State is in `<home>/events.db` (included in backups). There is no screen or API yet; failures are
logged by the gateway (`workflow <id> of user <id> failed (delivery ..., <error code>)`) and the run
itself is visible in the workflow's run list.

```
sqlite3 <home>/events.db "select workflow_id, state, block_key, error_code from deliveries where state != 'ok'"
```

## Not in the queue yet

Cron, webhooks, satellite hooks and vault/kanban/flow events still use the worker's own outbox
(where a rate-limited event now waits instead of being dropped).
