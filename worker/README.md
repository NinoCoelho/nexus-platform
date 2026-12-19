# worker — thin per-user wrapper

Subprocess spawned by the gateway's supervisor: imports the nexus loop with `HOME=<user's home>` and a registry per [`../docs/tools-classification.md`](../docs/tools-classification.md) — **without** local tools (physical absence) and **with** bridge proxy stubs for the enabled tools.

## Spawn contract (normative — `../docs/architecture.md`)

- required env: `NEXUS_USER_ID`, `NEXUS_USER_HOME`
- Unix UID **distinct** from the gateway's; ephemeral instance token scoped to `user_id`
- IPC via UDS `/run/nexus-platform/workers/<uid>.sock` (`0660` group `nexus-ipc`, directory `0750`) — never a TCP port
- idle eviction ~30 min with **graceful drain**; single-flight lock per `user_id`

## Today (skeleton)

A stub that validates the environment — the real loop lands in phase 1:

```bash
uv run python -m nexus_platform_worker
```
