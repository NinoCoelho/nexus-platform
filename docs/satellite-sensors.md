# Satellite sensors

A sensor watches the machine the satellite runs on and starts workflows when
something changes. Read-only, no LLM, no inbound port. Definitions are **local**
(`<data>/sensors.json`): the owner of the machine decides what is observed, the
server never defines a sensor. The file is reloaded when it changes; an invalid
file is refused and the previous configuration stays active.

```
nexus-satellite sensor list
nexus-satellite sensor check [name]    # samples once, prints value and whether `when` holds
```

```json
{ "sensors": [
  { "name": "cpu-hot", "kind": "sys", "metric": "cpu_pct", "interval": 15,
    "when": {"op": ">", "value": 90}, "clear": {"op": "<", "value": 70},
    "for": 60, "mode": "edge", "emit_clear": true },
  { "name": "inbox", "kind": "file", "metric": "count", "target": "/data/inbox",
    "when": {"op": ">=", "value": 1}, "mode": "level", "cooldown": 300 },
  { "name": "nginx-down", "kind": "process", "metric": "running", "target": "nginx",
    "when": {"op": "<", "value": 1}, "for": 30 },
  { "name": "db-up", "kind": "net", "metric": "reachable", "target": "10.0.0.5", "port": 5432,
    "when": {"op": "<", "value": 1}, "for": 20 }
]}
```

| kind | target | metrics |
|---|---|---|
| `file` | file or folder, **inside an allowed folder** (re-checked on every sample) | `exists`, `size`, `count` (entries), `age_s` (newest modification) |
| `process` | part of the process name (case-insensitive; only the name is read) | `running` (how many match) |
| `sys` | mount point for `disk_pct` | `cpu_pct`, `mem_pct`, `disk_pct` |
| `net` | host + `port` (TCP connect, 3 s) | `reachable` (1/0), `latency_ms` |

## Noise control (in the satellite, before anything leaves the machine)

* `when` / `clear`: with a `clear` threshold the state holds between the two, so a value
  hovering around the limit does not produce a storm (hysteresis). Without `clear`, the
  state ends as soon as `when` stops holding.
* `for`: `when` must hold continuously for N seconds (debounce).
* `mode`: `edge` (default) emits once when entering the state; `level` repeats every
  `cooldown` seconds (min 30) while it lasts.
* `emit_clear`: also emits when leaving the state.
* `interval` ≥ 5 s, at most 32 sensors.

## Delivery

An event is the hook `sensor-<name>` in the **same spool** as the hooks (see
`satellite-hooks.md`): store-and-forward, at-least-once with idempotency, gateway
rate limit and group flag `can_workflows`. The `sensor-` prefix is reserved: the HTTP
receiver and `hook secret` refuse it and a plain `hook` trigger cannot use it, so only a
local sensor can produce one. Payload: `{sensor, kind, metric, state: fired|cleared, value, at}`.
Each event is also written to the satellite audit log (`sensor_event`).

Workflow side:

```yaml
triggers:
  - {type: satellite, sensor: cpu-hot}              # state: fired (default) | cleared | any
  - {type: satellite, sensor: inbox, device: <id>}  # optional: only one satellite
# in stage args: ${trigger.event.body.value}, ${trigger.event.source}
```

## Announced to the server

The satellite tells the server which sensors it has, so the workflow editor can offer them in a dropdown:
the `hello` frame carries `sensors: [{name, kind, metric}]` (enabled, valid definitions only; empty if the
file is missing or invalid), and a `sensors` frame with the same list is sent when `sensors.json` is
reloaded with a different list while connected. Targets, paths, hosts and thresholds never leave the
machine. Older satellites announce nothing; the editor still accepts a typed name.

## Not implemented yet

`usb` and `command` sensors (the latter needs the local command policy). A local
timer is already covered by `cron` triggers. Sensors pause with the satellite
(`paused`) and while it is unpaired.
